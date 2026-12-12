"""UI grounding (Stage 3 S3-5) — knowing where things are.

The pipeline, in order:

    screen capture (tools/screen_watch.py — the capture half)
      -> detector (finds the elements)
      -> captioner (says what each one is — Qwen2.5-VL, the vision
         model already on disk, through tools/vision.py)
      -> OCR (reads the text on them, with confidence —
         tools/vision.py ocr_words, built in Stage 2 S5)
      -> NUMBERED element list
      -> the brain picks an element NUMBER
      -> deterministic code clicks the CENTRE of that element
         (through the S3-4 desktop executor, tools/desktop.py)
      -> read-back verification (the S3-0 rule) confirms the
         click did what was intended.

Raw vision-model coordinates are NEVER shipped. The numbered
list is the fix for that (best raw model 18.9% on hard
grounding; GUI-specific models 19-53%): a coordinate-shaped
pick from the model is refused plainly, and the click
coordinates are the centre of the picked element, computed by
deterministic code here, never model output.

The detector (decision Q34, coordinator decision on Bunny's
delegation, talk-through 2026-11-12): OmniParser is NOT used.
It is AGPL-licenced, and AGPL is a copyleft licence that would
force source-sharing of the combined work if distributed — and
Wren is a build we sell, so an AGPL component inside a sold
build is a legal risk. No AGPL code anywhere in the tree. The
detector is the ACCESSIBILITY-TREE-ONLY path: the UIA tree on
Windows (pywinauto, offered by install.py, asked never forced),
and the AT-SPI tree on Linux (pyatspi2, offered the same way
since the K/S/M fix, Nov 14 2026 — before that, Linux had no
detector at all and grounding refused there). Where no tree is
available the detector refuses plainly; that refusal is the
honest result, not a failure.

The detector is SWAPPABLE: it is one interface
(``detect(screenshot_path)`` returning ``{"ok", "elements",
"error"}``), and the list, the picking, and the clicking do
not know which detector filled the list. A different detector
can slot in later without touching any of them. The captioner
is swappable the same way (``caption_fn``).

The captioner (decision Q33, same delegation): MiniCPM-V 4.0
is OUT for now. The captioner starts on the vision model
already on disk (Qwen2.5-VL 7B + mmproj). No new model
download, no licence read needed for this step. Revisit later
if needed.

Small-eyes (decision Q35, same delegation): the vendors'-own
SmolVLM-500M is ACCEPTED as the phone captioner role — its
words always filtered through the 8B before reaching her —
but that is the PHONE side. It is not downloaded, wired, or
built here: the PC captioner is Qwen2.5-VL. The acceptance is
recorded in SWITCHES_AND_FEATURES.md as a port-time note.

Switches: none new. Grounding rides ``app_control`` (default
OFF) + vision — it is a way of aiming the hands that already
exist, not a new capability with its own on/off.

Gates, in order, before anything clicks: the app_control
switch + the automation gate (checked by the desktop
executor); the S3-0 allowlist (an app not on it is refused
plainly); the plan approval, which the steps engine enforces
before the executor is ever called; and read-back verification
after the click. A click that cannot verify its own result
counts as not verified, never as a success.

Stdlib + PIL only (plus pywinauto on Windows, inside the
detector, imported lazily). Never raises — a failed check, a
missing piece, or an unreadable screen is a plain message,
never a crash.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

# A pick shaped like coordinates, not an element number:
# "123,456", "(123, 456)", "x=123 y=456", "123 456".
_COORD_SHAPE = re.compile(
    r"^\s*\(?\s*\d+\s*[,x:;\s]\s*\d+\s*\)?\s*$"
    r"|^\s*x\s*=\s*\d+.*y\s*=\s*\d+",
    re.I)


def element_centre(element):
    """The centre of an element, computed by deterministic code
    from its bounding box — never from model output.

    ``element`` carries ``bbox`` as (left, top, right, bottom)
    in screen pixels. Returns (x, y) as ints.
    """
    try:
        left, top, right, bottom = [int(v) for v in element["bbox"]]
    except Exception:
        return None
    if right <= left or bottom <= top:
        return None
    return ((left + right) // 2, (top + bottom) // 2)


# --- The detector interface ------------------------------------------

class AccessibilityTreeDetector:
    """The accessibility-tree-only detector (Q34).

    On a Windows PC with pywinauto installed (install.py's
    one-time offer, asked never forced), walks the UIA tree and
    returns the visible, named, clickable-ish elements with
    their rectangles. Anywhere else — this sandbox, Linux, no
    UIA — it refuses plainly: there is no accessibility tree
    here to read, and it will not guess one.
    """

    name = "accessibility-tree"

    def detect(self, screenshot_path):
        try:
            from pywinauto import Desktop  # noqa: F401  (Windows-only)
        except Exception:
            return {"ok": False, "elements": [],
                    "error": "I cannot see the screen's elements on "
                             "this machine — there is no accessibility "
                             "tree here (UI Automation / pywinauto is "
                             "Windows-only and is not installed). "
                             "install.py offers it as a one-time "
                             "install, asked never forced; until then, "
                             "grounding stays a refusal, not a guess."}
        try:
            desktop = Desktop(backend="uia")
            elements = []
            for window in desktop.windows():
                try:
                    descendants = window.descendants()
                except Exception:
                    continue
                for item in descendants:
                    try:
                        rect = item.rectangle()
                        left, top, right, bottom = (
                            int(rect.left), int(rect.top),
                            int(rect.right), int(rect.bottom))
                        if right <= left or bottom <= top:
                            continue
                        try:
                            kind = str(item.element_info.control_type
                                       or "element")
                        except Exception:
                            kind = "element"
                        try:
                            label = (item.window_text() or "").strip()
                        except Exception:
                            label = ""
                        if not label:
                            continue
                        elements.append({
                            "kind": kind, "name": label,
                            "bbox": (left, top, right, bottom)})
                    except Exception:
                        continue
            if not elements:
                return {"ok": False, "elements": [],
                        "error": "UI Automation is here but no named "
                                 "element could be read from the "
                                 "screen — nothing to aim at, so I am "
                                 "stopping instead of guessing."}
            return {"ok": True, "elements": elements, "error": ""}
        except Exception as e:
            return {"ok": False, "elements": [],
                    "error": "I could not read the accessibility "
                             "tree (%s)." % e.__class__.__name__}


class AtspiDetector:
    """The Linux accessibility-tree detector (K/S/M, Nov 14 2026).

    The same interface as AccessibilityTreeDetector, for the
    other OS Wren must understand: AT-SPI over D-Bus (pyatspi2,
    via GObject Introspection) is Linux's equivalent of Windows
    UI Automation — every GTK/Qt app publishes its windows,
    buttons, and fields with role, name, and screen rectangle.
    The import is lazy, inside detect(): where pyatspi2 is not
    installed the detector refuses plainly, the same honesty
    as the Windows path. A tree that cannot be read is a plain
    refusal, never a guessed list. The walk is capped (depth
    and element count) so a huge desktop tree cannot hang the
    list; unnamed elements are skipped, same as the UIA walk.
    """

    name = "at-spi"

    # A desktop tree can be enormous (every menu item of every
    # app); the cap keeps the numbered list usable for the
    # brain and the walk bounded.
    _MAX_ELEMENTS = 300
    _MAX_DEPTH = 12

    def detect(self, screenshot_path):
        try:
            import gi
            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi
        except Exception:
            return {"ok": False, "elements": [],
                    "error": "I cannot see the screen's elements on "
                             "this machine — there is no accessibility "
                             "tree here (AT-SPI / pyatspi2 is not "
                             "installed). install.py offers it as a "
                             "one-time install, asked never forced; "
                             "until then, grounding stays a refusal, "
                             "not a guess."}
        try:
            desktop = Atspi.get_desktop(0)
        except Exception:
            return {"ok": False, "elements": [],
                    "error": "I could not reach the accessibility "
                             "tree (AT-SPI) on this machine."}
        elements = []
        try:
            self._walk(desktop, Atspi, elements, depth=0)
        except Exception:
            return {"ok": False, "elements": [],
                    "error": "I could not read the accessibility "
                             "tree (AT-SPI) on this machine."}
        if not elements:
            return {"ok": False, "elements": [],
                    "error": "AT-SPI is here but no named element "
                             "could be read from the screen — nothing "
                             "to aim at, so I am stopping instead of "
                             "guessing."}
        return {"ok": True, "elements": elements, "error": ""}

    def _walk(self, node, atspi, elements, depth):
        """One node's children, depth-first, into ``elements``."""
        if depth > self._MAX_DEPTH or len(elements) >= self._MAX_ELEMENTS:
            return
        try:
            count = node.get_child_count()
        except Exception:
            return
        for index in range(count or 0):
            if len(elements) >= self._MAX_ELEMENTS:
                return
            try:
                child = node.get_child_at_index(index)
            except Exception:
                continue
            if child is None:
                continue
            try:
                name = (child.get_name() or "").strip()
            except Exception:
                name = ""
            try:
                kind = str(child.get_role_name() or "element")
            except Exception:
                kind = "element"
            bbox = None
            try:
                component = child.get_component()
                if component is not None:
                    x, y = component.get_position(
                        atspi.CoordType.SCREEN)
                    width, height = component.get_size()
                    if width > 0 and height > 0:
                        bbox = (int(x), int(y),
                                int(x + width), int(y + height))
            except Exception:
                bbox = None
            if name and bbox:
                elements.append({"kind": kind, "name": name,
                                 "bbox": bbox})
            self._walk(child, atspi, elements, depth + 1)


def _default_detector():
    """The detector for this machine: the UIA tree on Windows,
    the AT-SPI tree anywhere else. Both refuse plainly where
    their library is not installed."""
    if os.name == "nt":
        return AccessibilityTreeDetector()
    return AtspiDetector()


# The detector in use. Swappable: assign any object with a
# ``detect(screenshot_path)`` method returning {"ok",
# "elements", "error"}, or a plain callable with the same
# shape — the list, the picking, and the clicking never know
# which one filled the list.
_detector = _default_detector()


def set_detector(detector):
    """Swap the detector in (a test double, or a future real
    detector). Returns the previous detector."""
    global _detector
    previous = _detector
    _detector = detector
    return previous


def get_detector():
    """The detector in use right now."""
    return _detector


def detector_name(detector=None):
    """A plain name for a detector, for the list header."""
    det = detector if detector is not None else _detector
    try:
        return getattr(det, "name", None) or type(det).__name__
    except Exception:
        return "detector"


def _run_detector(detector, screenshot_path):
    """One detector call, in the {"ok", "elements", "error"}
    shape, whatever the detector is. Never raises."""
    try:
        if callable(getattr(detector, "detect", None)):
            result = detector.detect(screenshot_path)
        elif callable(detector):
            result = detector(screenshot_path)
        else:
            return {"ok": False, "elements": [],
                    "error": "that detector has no detect step I "
                             "can call."}
    except Exception as e:
        return {"ok": False, "elements": [],
                "error": "the detector failed (%s)."
                         % e.__class__.__name__}
    if not isinstance(result, dict):
        return {"ok": False, "elements": [],
                "error": "the detector answered in a shape I do "
                         "not understand."}
    elements = result.get("elements") or []
    if not isinstance(elements, list):
        elements = []
    return {"ok": bool(result.get("ok")), "elements": elements,
            "error": result.get("error") or ""}


# --- The captioner ----------------------------------------------------

def _default_captioner(image_path, element):
    """The captioner: Qwen2.5-VL (Q33) describing one element.

    Crops the element out of the screenshot and asks the
    vision model, in a few words, what it is — through
    tools/vision.py describe_element, which is the real
    Qwen2.5-VL path on the device. When no vision model is
    loaded the caption is empty and the error says so plainly;
    an element with no caption still keeps its name and OCR
    text, so one missing caption never takes the list down.
    Returns {"ok", "text", "error"}.
    """
    try:
        from tools import vision as _vision
        return _vision.describe_element(image_path, element["bbox"])
    except Exception as e:
        return {"ok": False, "text": "",
                "error": "the captioner failed (%s)."
                         % e.__class__.__name__}


# --- The numbered list -------------------------------------------------

def _ocr_text_for(element, words):
    """The OCR words whose centre falls inside an element's
    box, in reading order, with the lowest confidence among
    them. Returns (text, min_conf) — min_conf is None when no
    word carried a confidence."""
    try:
        left, top, right, bottom = [int(v) for v in element["bbox"]]
    except Exception:
        return "", None
    found = []
    for word in words or []:
        try:
            wx = int(word.get("left", 0)) + int(word.get("width", 0)) // 2
            wy = int(word.get("top", 0)) + int(word.get("height", 0)) // 2
        except Exception:
            continue
        if left <= wx <= right and top <= wy <= bottom:
            found.append(word)
    if not found:
        return "", None
    text = " ".join((w.get("text") or "") for w in found).strip()
    confs = [w.get("conf") for w in found
             if isinstance(w.get("conf"), (int, float))]
    return text, (min(confs) if confs else None)


def _reading_order(elements):
    """Elements in reading order: top first, then left. Rows
    within 12 pixels count as the same row, so a row of
    buttons numbers left to right instead of by a pixel of
    height difference."""
    def key(element):
        try:
            left, top, _r, _b = [int(v) for v in element["bbox"]]
        except Exception:
            return (0, 0)
        return (top // 12, top, left)
    return sorted(elements, key=key)


def build_element_list(screenshot_path, detector=None,
                       caption_fn=None, use_ocr=True,
                       use_caption=True):
    """The pipeline's list: detector + captioner + OCR into a
    numbered element list for one screenshot.

    ``detector`` is any detector (default: the one in use);
    ``caption_fn(image_path, element)`` is any captioner
    returning {"ok", "text", "error"} (default: Qwen2.5-VL).
    Returns {"ok", "elements", "screenshot", "detector",
    "error"} where each element is:

        {"number", "kind", "name", "text", "text_conf",
         "caption", "bbox", "centre", "source"}

    ``text`` is the OCR text inside the element's box ("" when
    none); ``text_conf`` is the lowest word confidence, or None;
    ``caption`` is the vision model's few words ("" when the
    captioner could not say). ``centre`` is computed here by
    deterministic code. Never raises: a missing screenshot, a
    refusing detector, or an empty screen returns ok False
    with a plain error.
    """
    path = Path(screenshot_path) if screenshot_path else Path("")
    if not path.is_file():
        return {"ok": False, "elements": [], "screenshot": str(path),
                "detector": detector_name(detector),
                "error": "I could not find that screenshot: %s" % path}
    det = detector if detector is not None else _detector
    found = _run_detector(det, str(path))
    if not found.get("ok"):
        return {"ok": False, "elements": [], "screenshot": str(path),
                "detector": detector_name(det),
                "error": found.get("error") or
                "the detector could not find any elements."}
    raw = [e for e in found.get("elements") or []
           if isinstance(e, dict) and e.get("bbox")]
    if not raw:
        return {"ok": False, "elements": [], "screenshot": str(path),
                "detector": detector_name(det),
                "error": "the detector found no elements on this "
                         "screen — nothing to aim at."}
    words = []
    if use_ocr:
        try:
            from tools import vision as _vision
            ocr = _vision.ocr_words(str(path))
            if ocr.get("ok"):
                words = ocr.get("words") or []
        except Exception:
            words = []
    captioner = caption_fn if caption_fn is not None else _default_captioner
    elements = []
    for number, raw_element in enumerate(_reading_order(raw), start=1):
        bbox = tuple(int(v) for v in raw_element["bbox"])
        element = {
            "number": number,
            "kind": str(raw_element.get("kind") or "element"),
            "name": str(raw_element.get("name") or "").strip(),
            "text": "",
            "text_conf": None,
            "caption": "",
            "bbox": bbox,
            "centre": None,
            "source": detector_name(det),
        }
        element["centre"] = element_centre(element)
        if element["centre"] is None:
            continue
        text, conf = _ocr_text_for(element, words)
        element["text"] = text
        element["text_conf"] = conf
        if use_caption:
            try:
                caption = captioner(str(path), element)
            except Exception:
                caption = {"ok": False, "text": "", "error": "failed"}
            if isinstance(caption, dict) and caption.get("ok"):
                element["caption"] = (caption.get("text") or "").strip()
        elements.append(element)
    if not elements:
        return {"ok": False, "elements": [], "screenshot": str(path),
                "detector": detector_name(det),
                "error": "no element on this screen had a box I "
                         "could aim at."}
    # Re-number after dropping any element with no usable box.
    for number, element in enumerate(elements, start=1):
        element["number"] = number
    return {"ok": True, "elements": elements, "screenshot": str(path),
            "detector": detector_name(det), "error": ""}


def format_list(built):
    """The numbered list as plain text for the brain — number,
    kind, name, OCR text, caption. No coordinates: the brain
    picks a NUMBER, and the click coordinates are computed by
    code afterwards, never read off this list."""
    if not built.get("ok"):
        return built.get("error") or "no elements."
    lines = ["Elements on screen (pick one by number):"]
    for element in built.get("elements") or []:
        bits = ["%d. %s" % (element["number"], element["kind"])]
        if element.get("name"):
            bits.append("'%s'" % element["name"])
        if element.get("text"):
            conf = element.get("text_conf")
            if isinstance(conf, (int, float)):
                bits.append("text %r (OCR confidence %s)"
                            % (element["text"], int(conf)))
            else:
                bits.append("text %r" % element["text"])
        if element.get("caption"):
            bits.append("— %s" % element["caption"])
        lines.append(" ".join(bits))
    return "\n".join(lines)


# --- Picking: numbers only, never coordinates --------------------------

def _coordinate_shaped(pick):
    """True when a pick is shaped like coordinates, not an
    element number: a dict/tuple/list with x and y, a float,
    or a string like "123,456" or "(123, 456)" or "x=123 y=456".
    """
    if isinstance(pick, dict):
        keys = {str(k).lower() for k in pick}
        return bool(keys & {"x", "y", "left", "top"} or
                    len(keys) >= 2)
    if isinstance(pick, (list, tuple)):
        return len(pick) == 2
    if isinstance(pick, float):
        return True
    if isinstance(pick, str):
        return bool(_COORD_SHAPE.search(pick))
    return False


def pick_element(built, pick):
    """The brain's pick: an element NUMBER from a built list,
    or a NAME ("Save", "save button") matched against the
    list's names.

    Returns {"ok", "element", "error"}. A coordinate-shaped
    pick is REFUSED plainly — raw model coordinates are never
    accepted, and neither is any other shape that is not a
    plain element number or a name on the list. A number with
    no element, a name with no match, and a name matching more
    than one element are all refused plainly. Never raises.
    """
    elements = (built or {}).get("elements") or []
    if not (built or {}).get("ok") or not elements:
        return {"ok": False, "element": None,
                "error": "there is no element list to pick from."}
    if _coordinate_shaped(pick):
        return {"ok": False, "element": None,
                "error": "I only pick by element number — say the "
                         "number from the list (like 2), never "
                         "coordinates. Coordinates from a model are "
                         "never trusted for a click."}
    number = None
    if isinstance(pick, bool):
        number = None
    elif isinstance(pick, int):
        number = pick
    elif isinstance(pick, str):
        text = pick.strip()
        if text.isdigit():
            number = int(text)
        else:
            # A name: strip a trailing "button"/"element" (the
            # chat and step parsers leave it in), then match
            # case-insensitively against the list's names. One
            # match clicks; none or several is a plain refusal
            # — never a guessed element.
            name = re.sub(r"\s+(?:button|element)\s*$", "",
                          text.lower()).strip()
            matches = [e for e in elements
                       if str(e.get("name") or "").strip().lower()
                       == name]
            if len(matches) == 1:
                return {"ok": True, "element": matches[0],
                        "error": ""}
            if not matches:
                return {"ok": False, "element": None,
                        "error": "there is no element called %r on "
                                 "this list — %r is not a number on "
                                 "it either; pick one by its number "
                                 "instead." % (pick, pick)}
            return {"ok": False, "element": None,
                    "error": "more than one element is called %r — "
                             "say the number from the list instead."
                             % (pick,)}
    if number is None:
        return {"ok": False, "element": None,
                "error": "pick an element by its number from the "
                         "list — %r is not a number on it." % (pick,)}
    for element in elements:
        if element.get("number") == number:
            return {"ok": True, "element": element, "error": ""}
    return {"ok": False, "element": None,
            "error": "there is no element %d on this list — the "
                     "list has %d element(s)." % (number, len(elements))}


# --- Clicking: the centre, through the S3-4 executor --------------------

def _desktop_click(element, app=None, switches=None,
                   allowlist_base=None, invoked=False):
    """The real click: the element's centre, computed here,
    handed to the S3-4 desktop executor as a click step. The
    executor runs its own gates (switch, allowlist, read-back)
    and its own ladder — UIA by the element's name when it is
    there, blind input at the centre coordinates as the last
    resort, with a witness. The centre in the step is the one
    computed here; the model never supplies a coordinate.
    ``invoked`` is a chat turn or CLI call, not a plan step —
    it skips the automation check only (see the executor)."""
    try:
        from tools import desktop as _desktop
    except Exception as e:
        return {"ok": False, "tool": "app_control",
                "needs_you": False, "verified": False,
                "read_back": "",
                "note": "the desktop executor could not be loaded "
                        "(%s)." % e.__class__.__name__}
    centre = element_centre(element)
    if centre is None:
        return {"ok": False, "tool": "app_control",
                "needs_you": False, "verified": False,
                "read_back": "",
                "note": "that element has no box I can aim at."}
    name = (element.get("name") or element.get("text") or
            element.get("kind") or "element")
    step = {"text": "click %s" % name, "action": "click",
            "app": app, "element": name,
            "x": centre[0], "y": centre[1]}
    return _desktop.execute_app_step(
        step, switches=switches, allowlist_base=allowlist_base,
        invoked=invoked, capture=_desktop.screen_witness())


def click_element(element, app=None, switches=None,
                  allowlist_base=None, click_fn=None, invoked=False):
    """Click the CENTRE of one element. The centre is computed
    here by deterministic code (element_centre) and passed to
    the click function; ``click_fn(element, centre, app)`` is
    injectable for tests — the real one is the S3-4 desktop
    executor. Returns the click result plus the centre that
    was clicked, so a caller can assert it. ``invoked`` is a
    chat turn or CLI call, not a plan step (it skips the
    automation check only). Never raises."""
    if not isinstance(element, dict) or not element.get("bbox"):
        return {"ok": False, "centre": None, "verified": False,
                "note": "that is not an element I can click."}
    centre = element_centre(element)
    if centre is None:
        return {"ok": False, "centre": None, "verified": False,
                "note": "that element has no box I can aim at."}
    try:
        if click_fn is not None:
            result = click_fn(element, centre, app)
        else:
            result = _desktop_click(element, app=app,
                                    switches=switches,
                                    allowlist_base=allowlist_base,
                                    invoked=invoked)
    except Exception as e:
        return {"ok": False, "centre": centre, "verified": False,
                "note": "the click failed (%s)."
                        % e.__class__.__name__}
    if not isinstance(result, dict):
        result = {"ok": False, "note": "the click answered in a "
                                       "shape I do not understand."}
    out = dict(result)
    out["centre"] = centre
    return out


def verify_click(element, app=None, detector=None,
                 screenshot_path=None, verify_fn=None):
    """Read-back verification (the S3-0 rule) after a click:
    is the click's effect visible? The default check re-reads
    the screen through the detector and reports whether the
    clicked element is gone or the list changed; ``verify_fn``
    (element, app) -> {"verified", "read_back"} overrides it.
    Returns {"verified", "read_back"}. Never raises — a check
    that cannot run says so plainly and counts as NOT
    verified.
    """
    try:
        if verify_fn is not None:
            result = verify_fn(element, app)
            if isinstance(result, dict):
                return {"verified": bool(result.get("verified")),
                        "read_back": result.get("read_back") or ""}
            return {"verified": False,
                    "read_back": "the check answered in a shape I "
                                 "do not understand."}
        if screenshot_path:
            after = build_element_list(
                screenshot_path, detector=detector,
                use_ocr=False, use_caption=False)
            if not after.get("ok"):
                return {"verified": False,
                        "read_back": "I could not read the screen "
                                     "back after the click (%s)."
                                     % after.get("error")}
            names = [e.get("name") for e in after["elements"]]
            if element.get("name") and element["name"] not in names:
                return {"verified": True,
                        "read_back": "%r is gone from the screen "
                                     "after the click."
                                     % element["name"]}
            return {"verified": False,
                    "read_back": "the screen still shows %r after "
                                 "the click — I cannot tell whether "
                                 "it landed."
                                 % (element.get("name") or "the element")}
        return {"verified": False,
                "read_back": "nothing here could read the screen "
                             "back after the click — not verified."}
    except Exception as e:
        return {"verified": False,
                "read_back": "the read-back check failed (%s)."
                             % e.__class__.__name__}


def click_picked(built, pick, app=None, switches=None,
                 allowlist_base=None, click_fn=None,
                 verify_fn=None, screenshot_path=None,
                 detector=None, invoked=False, rebuild_fn=None):
    """Pick a number and click its centre, then verify.

    One call for the whole brain-side half: pick_element,
    click_element, verify_click. Returns {"ok", "element",
    "centre", "verified", "read_back", "note", "regrounded"}.
    ``ok`` is True only when the click ran AND the read-back
    verified it — an unverified click is a failure here, per
    the S3-0 rule.

    Verify-after-click (V36, plan step 8, the OSWorld
    lesson): when the click ran but the read-back could not
    verify it, the list is re-grounded ONCE from a fresh
    screen read and the same number/name is picked and
    clicked again, instead of pressing on blindly. ``rebuild_fn``
    supplies the fresh list when given (tests pass one); by
    default the re-ground is a fresh ``ground()`` capture
    through the same detector. A re-ground that cannot run,
    or a second click that still does not verify, is a
    failure that says so plainly — never a third try. Never
    raises.
    """
    try:
        def _attempt(built_list):
            """One pick + click + verify round. Returns
            (result, clicked_ok): clicked_ok is True only
            when the click itself ran, so the caller knows
            whether a re-ground is worth trying."""
            picked = pick_element(built_list, pick)
            if not picked.get("ok"):
                return ({"ok": False, "element": None, "centre": None,
                         "verified": False, "read_back": "",
                         "regrounded": False,
                         "note": picked.get("error")}, False)
            element = picked["element"]
            clicked = click_element(
                element, app=app, switches=switches,
                allowlist_base=allowlist_base,
                click_fn=click_fn, invoked=invoked)
            if not clicked.get("ok"):
                return ({"ok": False, "element": element,
                         "centre": clicked.get("centre"),
                         "verified": False, "read_back": "",
                         "regrounded": False,
                         "note": clicked.get("note") or
                         "the click did not run."}, False)
            if verify_fn is None and screenshot_path is None:
                # No separate verifier was passed — the
                # production chat and plan paths call it this
                # way. The desktop executor already read the
                # click back itself (the UIA window title, or
                # the blind screen-change check), so its
                # verification IS the read-back: a click the
                # executor verified counts as done, and a
                # click it could not verify counts as not done.
                # Before this fix the check below ran with
                # nothing to check against and every production
                # click came back "not verified", even when it
                # had landed.
                verified = bool(clicked.get("verified"))
                read_back = (clicked.get("read_back")
                             or clicked.get("note") or "")
                return ({"ok": verified, "element": element,
                         "centre": clicked.get("centre"),
                         "verified": verified, "read_back": read_back,
                         "regrounded": False,
                         "note": (read_back if verified else
                                  "the click ran but I could not "
                                  "verify what it did — not counted "
                                  "as done. %s" % read_back)}, True)
            check = verify_click(element, app=app, detector=detector,
                                 screenshot_path=screenshot_path,
                                 verify_fn=verify_fn)
            verified = bool(check.get("verified"))
            return ({"ok": verified, "element": element,
                     "centre": clicked.get("centre"),
                     "verified": verified,
                     "read_back": check.get("read_back") or "",
                     "regrounded": False,
                     "note": (check.get("read_back") or ""
                              if verified else
                              "the click ran but I could not verify "
                              "what it did — not counted as done. %s"
                              % check.get("read_back"))}, True)

        first, clicked_ok = _attempt(built)
        if first.get("ok") or not clicked_ok:
            # Verified at once, or the click never ran (a bad
            # pick, a refused click) — there is nothing a
            # re-ground could fix, so no second try.
            return first
        # The click ran but the read-back could not verify it:
        # re-ground ONCE from a fresh screen read, then pick
        # the same number/name and click again.
        try:
            if rebuild_fn is not None:
                fresh = rebuild_fn()
            else:
                fresh = ground(detector=detector)
        except Exception as exc:
            fresh = {"ok": False,
                     "error": "the re-ground failed (%s)."
                              % exc.__class__.__name__}
        if not isinstance(fresh, dict) or not fresh.get("ok"):
            first["note"] = (first["note"]
                             + " I tried to re-ground once, but "
                               "the fresh screen read failed%s — "
                               "not pressed on blindly."
                             % ((" (%s)" % fresh.get("error"))
                                if isinstance(fresh, dict)
                                and fresh.get("error") else ""))
            return first
        second, _second_clicked = _attempt(fresh)
        second["regrounded"] = True
        if second.get("ok"):
            second["note"] = ("Re-grounded once and it landed: %s"
                              % (second.get("read_back")
                                 or second.get("note") or ""))
            return second
        second["note"] = (first["note"]
                          + " I re-grounded once and tried again, "
                            "but still could not verify it%s — not "
                            "pressed on blindly."
                          % ((" (%s)" % second.get("note"))
                             if second.get("note") else ""))
        return second
    except Exception as e:
        return {"ok": False, "element": None, "centre": None,
                "verified": False, "read_back": "",
                "regrounded": False,
                "note": "the grounded click failed (%s)."
                        % e.__class__.__name__}


# --- The whole pipeline, one call --------------------------------------

def switch_blocked(switches=None):
    """The plain reason grounding is blocked right now, or None.

    Grounding rides app_control (default OFF) + vision:
    master OFF blocks it, like every other
    writing command, and app_control OFF blocks it too. The
    automation switch is NOT checked here — it gates
    plan-running, and a chat turn or a CLI call is an invoked
    command, not a plan; the steps engine applies its own
    full gate (including automation) before this module is
    reached. Never raises.
    """
    try:
        s = dict(switches or {})
        if not s.get("master", True):
            return ("Master switch is OFF — I cannot look at the " "screen. Turn the Master switch on in the Switches tab.")
        if not s.get("app_control", False):
            return ("App control is OFF — turn it on to let me see "
                    "the screen and pick things on it.")
        return None
    except Exception:
        return None


def ground(screenshot_path=None, detector=None, caption_fn=None,
           use_ocr=True, use_caption=True):
    """Capture (when no screenshot is given) then build the
    numbered list for the screen right now.

    Returns the build_element_list result, plus "capture" —
    {"ok", "path", "error"} — when a fresh capture was taken.
    A capture that cannot run is a plain refusal, not a guess.
    Never raises.
    """
    capture = {"ok": True, "path": screenshot_path or "", "error": ""}
    if not screenshot_path:
        try:
            from tools import screen_watch as _watch
            path, error = _watch.capture_screenshot()
            if path is None:
                return {"ok": False, "elements": [], "screenshot": "",
                        "detector": detector_name(detector),
                        "capture": {"ok": False, "path": "",
                                    "error": error or "capture failed"},
                        "error": error or "I could not capture the "
                                         "screen."}
            screenshot_path = str(path)
            capture = {"ok": True, "path": screenshot_path, "error": ""}
        except Exception as e:
            return {"ok": False, "elements": [], "screenshot": "",
                    "detector": detector_name(detector),
                    "capture": {"ok": False, "path": "",
                                "error": str(e)},
                    "error": "the screen capture failed (%s)."
                             % e.__class__.__name__}
    built = build_element_list(screenshot_path, detector=detector,
                               caption_fn=caption_fn, use_ocr=use_ocr,
                               use_caption=use_caption)
    built["capture"] = capture
    return built


# --- Chat ------------------------------------------------------------
# The chat door (Nov 14 sweep fix): "what is on the screen"
# lists the numbered elements; "click element 3" / "click the
# Save button" picks one by number or by name, never by
# coordinates. Narrow on purpose: a name pick must name a
# button or an element, so "click here to download" is
# ordinary chat, not a screen pick. The switch gate runs
# here, before any capture: with App control off, the turn
# gets the plain reason, never a list.

_LIST_RES = (
    r"(what'?s|what is) on (the )?screen",
    r"(show|list|describe)( me)? (the )?(screen|elements)",
    r"what (can you see|is) on (the )?screen",
    r"look at (the )?screen",
)
_PICK_NUM_RE = re.compile(
    r"(?:click|pick|press|tap)\s+(?:element\s+|number\s+)?"
    r"#?(\d+)\s*(?:in\s+(.+?))?\s*$")
_PICK_NAME_RE = re.compile(
    r"(?:click|pick|press|tap)\s+(?:the\s+)?"
    r"(.+?)\s+(?:button|element)\s*(?:in\s+(.+?))?\s*$")


def parse_ground_request(text):
    """The grounding request in a chat turn, or None when the
    turn is not about the screen.

    Returns ("list", None, None) or ("pick", pick, app) where
    pick is an int (by number) or a name string, and app is
    the named app or None. Never raises; an ordinary turn is
    None, never swallowed.
    """
    try:
        low = " ".join(str(text or "").split()).lower()
        if not low:
            return None
        # Forgiving (Nov 14): politeness around the request
        # ("can you click number 3 in notepad please") lands,
        # and the verb may sit anywhere in the turn. A
        # negation before the verb refuses it ("don't click
        # that" is not a click).
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness(low)
        for pat in _LIST_RES:
            if re.search(pat, stripped):
                return ("list", None, None)
        m = _PICK_NUM_RE.search(stripped)
        if m:
            if _pm.negated_before(stripped, m.start()):
                return None
            return ("pick", int(m.group(1)),
                    (m.group(2) or "").strip() or None)
        m = _PICK_NAME_RE.search(stripped)
        if m:
            if _pm.negated_before(stripped, m.start()):
                return None
            return ("pick", m.group(1).strip(),
                    (m.group(2) or "").strip() or None)
        return None
    except Exception:
        return None


def handle_chat_turn(text, switches=None):
    """One grounding turn in chat (CLI + GUI talk paths).
    Returns the reply string, or None when the turn is not a
    screen request. Never raises."""
    try:
        parsed = parse_ground_request(text)
        if parsed is None:
            return None
        kind, pick, app = parsed
        blocked = switch_blocked(switches)
        if blocked:
            return blocked
        built = ground()
        if not built.get("ok"):
            return (built.get("error")
                    or "I could not look at the screen.")
        if kind == "list":
            return format_list(built)
        if app is None:
            # A pick in an app that is not named waits for the
            # owner — the same wait as the steps engine — never
            # a guessed app, and never a click attempt that
            # would refuse for the wrong reason.
            return ("I don't know which app that element is in — "
                    "name the app and I'll click it.")
        result = click_picked(built, pick, app=app,
                              switches=switches, invoked=True)
        if not result.get("ok"):
            return result.get("note") or "I could not click that."
        if result.get("verified"):
            return (result.get("read_back")
                    or "Clicked it — verified.")
        return ("I clicked it, but I could not verify it worked — "
                "check the screen.")
    except Exception:
        # A matched screen request that fails after the match
        # must still answer plainly — returning None here would
        # silently hand the turn to ordinary chat, which would
        # answer about the screen without ever looking at it.
        return ("Something went wrong with that screen request "
                "just now — try asking again.")
