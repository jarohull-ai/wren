"""Tests for Stage 3 S3-5: UI grounding (tools/grounding.py
+ the captioner leg in tools/vision.py + the capture half in
tools/screen_watch.py).

The pipeline is real code with a swappable detector/captioner:
tests use a fake detector over a KNOWN screenshot (three
drawn boxes with real text in them) plus the REAL OCR leg
(tesseract, per-word confidence), and a stub captioner — the
7B vision model is never loaded in tests. The real Qwen2.5-VL
captioner path is wired for the device (tools/vision.py
describe_element -> describe_with_vlm -> brain.generate_vision)
and is tested here only for its honest no-model refusal.

The sandbox has no Windows UIA tree, so the
accessibility-tree-only detector's honest result here is a
plain refusal, not a failure: these tests assert the refusal.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from PIL import Image, ImageDraw, ImageFont

from tools import grounding as gnd
from tools import screen_watch as watch
from tools import vision as vision

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

# Three known elements, drawn as boxes with real text inside.
# Bboxes are (left, top, right, bottom) in screen pixels.
BOXES = [
    {"kind": "Button", "name": "Save",
     "bbox": (60, 60, 220, 120)},
    {"kind": "Button", "name": "Cancel",
     "bbox": (300, 60, 480, 120)},
    {"kind": "TextBox", "name": "Search",
     "bbox": (60, 180, 360, 240)},
]


def _screenshot(tmp_path):
    """A known screenshot: white, three boxes, each labelled
    in large type so the real OCR leg can read it."""
    path = tmp_path / "screen.png"
    img = Image.new("RGB", (800, 400), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(FONT, 32)
    except Exception:
        font = ImageFont.load_default()
    for box in BOXES:
        left, top, right, bottom = box["bbox"]
        # Light-grey borders, not black: a heavy black border
        # defeats tesseract's layout analysis entirely (it reads
        # nothing at any psm), while a light border reads fine.
        # That is a real tesseract limit on bordered controls,
        # not a fixture trick — noted in the S3-5 report.
        draw.rectangle([left, top, right, bottom],
                       outline="#c0c0c0", width=2)
        draw.text((left + 12, top + 12), box["name"],
                  fill="black", font=font)
    img.save(str(path), "PNG")
    return str(path)


class FakeDetector:
    """A detector over the known screenshot. Deliberately
    returns the elements OUT of reading order, so the test
    proves the list orders them, not the detector."""

    name = "fake-detector"

    def detect(self, screenshot_path):
        return {"ok": True,
                "elements": [dict(BOXES[2]), dict(BOXES[1]),
                             dict(BOXES[0])],
                "error": ""}


class SecondDetector:
    """A second, different detector — the swappability proof:
    the same list / pick / click code must work with it."""

    name = "second-detector"

    def detect(self, screenshot_path):
        return {"ok": True,
                "elements": [{"kind": "Button", "name": "OK",
                              "bbox": (100, 100, 200, 150)}],
                "error": ""}


def _caption_stub(image_path, element):
    return {"ok": True,
            "text": "a %s called %s" % (
                element.get("kind", "element").lower(),
                element.get("name") or "thing"),
            "error": ""}


def _build(tmp_path, detector=None, **kw):
    kw.setdefault("caption_fn", _caption_stub)
    return gnd.build_element_list(
        _screenshot(tmp_path), detector=detector or FakeDetector(),
        **kw)


# --- The numbered list ---------------------------------------------------

def test_list_has_the_right_elements_in_the_right_order(tmp_path):
    built = _build(tmp_path)
    assert built["ok"] is True
    assert built["detector"] == "fake-detector"
    names = [e["name"] for e in built["elements"]]
    assert names == ["Save", "Cancel", "Search"]
    numbers = [e["number"] for e in built["elements"]]
    assert numbers == [1, 2, 3]
    kinds = [e["kind"] for e in built["elements"]]
    assert kinds == ["Button", "Button", "TextBox"]


def test_list_carries_the_real_ocr_text_with_confidence(tmp_path):
    built = _build(tmp_path)
    assert built["ok"] is True
    by_name = {e["name"]: e for e in built["elements"]}
    for name in ("Save", "Cancel", "Search"):
        element = by_name[name]
        assert element["text"] == name
        assert element["text_conf"] is not None
        assert element["text_conf"] > 0
    # The captioner stub's words land on the elements too.
    assert by_name["Save"]["caption"] == "a button called Save"
    assert by_name["Search"]["caption"] == "a textbox called Search"


def test_formatted_list_shows_numbers_not_coordinates(tmp_path):
    built = _build(tmp_path)
    text = gnd.format_list(built)
    assert "1. Button 'Save'" in text
    assert "2. Button 'Cancel'" in text
    assert "3. TextBox 'Search'" in text
    # No coordinates anywhere in what the brain is shown.
    assert "centre" not in text.lower()
    assert "(140, 90)" not in text
    assert "(390, 90)" not in text
    assert "(210, 210)" not in text


def test_missing_screenshot_is_a_plain_refusal(tmp_path):
    built = gnd.build_element_list(
        str(tmp_path / "no-such-screen.png"),
        detector=FakeDetector(), caption_fn=_caption_stub)
    assert built["ok"] is False
    assert "could not find" in built["error"]


def test_detector_refusal_reaches_the_list_plainly(tmp_path):
    class RefusingDetector:
        name = "refusing"

        def detect(self, path):
            return {"ok": False, "elements": [],
                    "error": "no tree here."}

    built = gnd.build_element_list(
        _screenshot(tmp_path), detector=RefusingDetector(),
        caption_fn=_caption_stub)
    assert built["ok"] is False
    assert built["error"] == "no tree here."


# --- The accessibility-tree-only detector --------------------------------

def test_accessibility_tree_detector_refuses_plainly_here(tmp_path):
    # The sandbox is Linux with no UIA tree and no pywinauto:
    # the honest result is a plain refusal, not a failure.
    detector = gnd.AccessibilityTreeDetector()
    result = detector.detect(_screenshot(tmp_path))
    assert result["ok"] is False
    assert "accessibility tree" in result["error"].lower()
    assert "not installed" in result["error"]
    built = gnd.build_element_list(
        _screenshot(tmp_path), detector=detector,
        caption_fn=_caption_stub)
    assert built["ok"] is False


# --- Picking: numbers only ------------------------------------------------

def test_pick_a_number_returns_that_element(tmp_path):
    built = _build(tmp_path)
    picked = gnd.pick_element(built, 2)
    assert picked["ok"] is True
    assert picked["element"]["name"] == "Cancel"
    assert picked["element"]["number"] == 2
    # The string form of a number works too.
    assert gnd.pick_element(built, "3")["element"]["name"] == "Search"


def test_pick_a_missing_number_is_refused_plainly(tmp_path):
    built = _build(tmp_path)
    for bad in (0, 4, 99, -1):
        result = gnd.pick_element(built, bad)
        assert result["ok"] is False
        assert "no element" in result["error"]


def test_pick_by_name_matches_the_list(tmp_path):
    # Nov 14 sweep fix: the chat and step doors hand a NAME
    # to the picker ("Save", "save button"), so a name must
    # resolve against the list — case-insensitively, with or
    # without a trailing "button"/"element".
    built = _build(tmp_path)
    assert gnd.pick_element(built, "Save")["element"]["number"] == 1
    assert gnd.pick_element(built, "save")["element"]["number"] == 1
    assert gnd.pick_element(
        built, "save button")["element"]["number"] == 1
    assert gnd.pick_element(
        built, "Search")["element"]["number"] == 3


def test_pick_by_unknown_or_ambiguous_name_is_refused(tmp_path):
    built = _build(tmp_path)
    result = gnd.pick_element(built, "Nope")
    assert result["ok"] is False
    assert "no element called" in result["error"]
    # Two elements with the same name: no guessing, say the
    # number instead.
    built["elements"] = list(built["elements"]) + [
        {"number": 4, "kind": "Button", "name": "Save",
         "bbox": (500, 60, 660, 120)}]
    result = gnd.pick_element(built, "Save")
    assert result["ok"] is False
    assert "more than one element" in result["error"]


def test_coordinate_shaped_picks_are_refused_plainly(tmp_path):
    built = _build(tmp_path)
    bad_picks = [
        "(140, 90)", "140,90", "140 90", "x=140 y=90",
        {"x": 140, "y": 90}, {"left": 140, "top": 90},
        [140, 90], (140, 90), 140.5, "two", True, None,
    ]
    for bad in bad_picks:
        result = gnd.pick_element(built, bad)
        assert result["ok"] is False, bad
        assert result["element"] is None
        assert ("element number" in result["error"]
                or "not a number" in result["error"]), bad


def test_pick_from_no_list_is_refused(tmp_path):
    result = gnd.pick_element({"ok": False, "elements": []}, 1)
    assert result["ok"] is False
    assert "no element list" in result["error"]


# --- Clicking: the centre, computed by code --------------------------------

def test_click_is_the_centre_of_the_picked_element(tmp_path):
    built = _build(tmp_path)
    picked = gnd.pick_element(built, 2)["element"]
    seen = {}

    def click_fn(element, centre, app):
        seen["element"] = element
        seen["centre"] = centre
        seen["app"] = app
        return {"ok": True, "verified": True,
                "read_back": "clicked", "note": "clicked"}

    result = gnd.click_element(picked, app="notepad",
                               click_fn=click_fn)
    assert result["ok"] is True
    # Cancel's box is (300, 60, 480, 120): centre (390, 90).
    assert seen["centre"] == (390, 90)
    assert result["centre"] == (390, 90)
    assert seen["element"] is picked
    assert seen["app"] == "notepad"


def test_click_centre_is_computed_not_from_the_model(tmp_path):
    # Every element's centre is its own box's centre, whatever
    # the brain said: the model never supplies a coordinate.
    built = _build(tmp_path)
    for element in built["elements"]:
        left, top, right, bottom = element["bbox"]
        assert element["centre"] == (
            (left + right) // 2, (top + bottom) // 2)


def test_click_picked_verifies_or_it_does_not_count(tmp_path):
    built = _build(tmp_path)
    clicks = []

    def click_fn(element, centre, app):
        clicks.append(centre)
        return {"ok": True, "verified": False,
                "read_back": "", "note": "clicked"}

    # Read-back says it landed: done.
    done = gnd.click_picked(
        built, 1, click_fn=click_fn,
        verify_fn=lambda el, app: {"verified": True,
                                   "read_back": "Save is gone."})
    assert done["ok"] is True
    assert done["verified"] is True
    assert done["element"]["name"] == "Save"
    assert done["centre"] == (140, 90)
    assert clicks == [(140, 90)]
    # Read-back cannot tell: the click ran but does not count.
    undone = gnd.click_picked(
        built, 1, click_fn=click_fn,
        verify_fn=lambda el, app: {"verified": False,
                                   "read_back": "still there."})
    assert undone["ok"] is False
    assert undone["verified"] is False
    assert "could not verify" in undone["note"]
    # A coordinate-shaped pick never reaches the click at all.
    refused = gnd.click_picked(
        built, "(140, 90)", click_fn=click_fn,
        verify_fn=lambda el, app: {"verified": True,
                                   "read_back": "x"})
    assert refused["ok"] is False
    assert refused["centre"] is None
    assert "element number" in refused["note"]


def test_verify_click_with_a_fresh_list(tmp_path):
    # Re-reading the screen after a click: the clicked element
    # gone means verified; still there means not verified.
    built = _build(tmp_path)
    save = gnd.pick_element(built, 1)["element"]
    gone = gnd.verify_click(
        save, screenshot_path=_screenshot(tmp_path),
        detector=SecondDetector())
    assert gone["verified"] is True
    assert "gone from the screen" in gone["read_back"]
    still = gnd.verify_click(
        save, screenshot_path=_screenshot(tmp_path),
        detector=FakeDetector())
    assert still["verified"] is False


# --- The detector is swappable ----------------------------------------------

def test_second_detector_drives_the_same_list_pick_click(tmp_path):
    built = _build(tmp_path, detector=SecondDetector())
    assert built["ok"] is True
    assert built["detector"] == "second-detector"
    assert [e["name"] for e in built["elements"]] == ["OK"]
    assert built["elements"][0]["number"] == 1
    seen = {}

    def click_fn(element, centre, app):
        seen["centre"] = centre
        return {"ok": True, "note": "clicked"}

    done = gnd.click_picked(
        built, 1, click_fn=click_fn,
        verify_fn=lambda el, app: {"verified": True,
                                   "read_back": "OK is gone."})
    assert done["ok"] is True
    assert seen["centre"] == (150, 125)  # (100+200)//2, (100+150)//2


def test_set_detector_swaps_and_restores(tmp_path):
    previous = gnd.set_detector(SecondDetector())
    try:
        assert gnd.get_detector().name == "second-detector"
        built = gnd.build_element_list(
            _screenshot(tmp_path), caption_fn=_caption_stub)
        assert built["detector"] == "second-detector"
        assert [e["name"] for e in built["elements"]] == ["OK"]
    finally:
        gnd.set_detector(previous)
    assert isinstance(gnd.get_detector(),
                      type(gnd._default_detector()))


# --- The whole pipeline -------------------------------------------------------

def test_ground_builds_the_list_from_a_screenshot(tmp_path):
    result = gnd.ground(_screenshot(tmp_path),
                        detector=FakeDetector(),
                        caption_fn=_caption_stub)
    assert result["ok"] is True
    assert result["capture"]["ok"] is True
    assert [e["name"] for e in result["elements"]] == [
        "Save", "Cancel", "Search"]


def test_ground_without_a_screenshot_tries_a_capture(tmp_path):
    # No screenshot given: it captures the screen (which works
    # under xvfb and refuses plainly without a display) and
    # then the default detector refuses plainly here — either
    # way the result is honest, never a guess.
    result = gnd.ground(detector=FakeDetector(),
                        caption_fn=_caption_stub)
    if result["ok"]:
        assert result["capture"]["ok"] is True
        assert result["elements"]
    else:
        assert result["error"]


def test_capture_screenshot_round_trip(tmp_path):
    path, error = watch.capture_screenshot(
        str(tmp_path / "shot.png"))
    if path is None:
        # No display to grab (run without xvfb): plain refusal.
        assert error
        return
    assert Path(path).is_file()
    img = Image.open(path)
    assert img.size[0] > 0 and img.size[1] > 0


# --- The captioner leg ----------------------------------------------------------

def test_describe_element_refuses_plainly_with_no_vision_model(tmp_path):
    # The real Qwen2.5-VL path, with no vision model loaded:
    # it must say so plainly, never load the 7B in a test.
    shot = _screenshot(tmp_path)
    result = vision.describe_element(shot, (60, 60, 220, 120))
    assert result["ok"] is False
    assert result["text"] == ""
    # The refusal must be ABOUT the missing vision model. A
    # crash inside the captioner also returns ok False with a
    # non-empty error — the missing `tempfile` import made
    # every call fail with "the captioner failed (NameError)"
    # (Nov 29) and the bare non-empty check hid it. Both
    # genuine wordings name the model.
    err = result["error"].lower()
    assert "vision" in err or "brain" in err or "model" in err


def test_describe_element_refuses_a_bad_box(tmp_path):
    shot = _screenshot(tmp_path)
    for bad in ((0, 0, 0, 0), (220, 120, 60, 60), "nope"):
        result = vision.describe_element(shot, bad)
        assert result["ok"] is False
        assert "no box" in result["error"]


def test_list_survives_a_captioner_that_cannot_say(tmp_path):
    # One missing caption never takes the list down: the
    # element keeps its name and OCR text.
    def silent_captioner(image_path, element):
        return {"ok": False, "text": "",
                "error": "no vision model is loaded."}

    built = _build(tmp_path, caption_fn=silent_captioner)
    assert built["ok"] is True
    assert built["elements"][0]["name"] == "Save"
    assert built["elements"][0]["text"] == "Save"
    assert built["elements"][0]["caption"] == ""


# --- K/S/M fixes (Nov 14 2026): the executor's own verification ------
# counts when no separate verifier is passed, and the AT-SPI tree
# is the Linux detector. ----------------------------------------------


ON = {"master": True,
      "automation": True, "app_control": True}


def _fake_click_ok(verified, read_back="the Save button is pressed"):
    def fake_click(element, app=None, switches=None, **kw):
        return {"ok": True, "centre": (150, 90),
                "verified": verified, "read_back": read_back}
    return fake_click


def test_click_picked_uses_executor_verification_when_no_verifier(
        monkeypatch, tmp_path):
    # Production chat + plan + CLI paths pass no verify_fn and no
    # screenshot: the click used to be reported as not done even
    # when the executor had verified it. The executor's own
    # verified flag is the read-back in that shape.
    built = _build(tmp_path)
    monkeypatch.setattr(gnd, "click_element",
                        _fake_click_ok(True))
    result = gnd.click_picked(built, 1, app="notepad", switches=ON)
    assert result["ok"] is True
    assert result["verified"] is True
    assert "Save" in result["read_back"]


def test_click_picked_still_reports_an_unverified_click_as_not_done(
        monkeypatch, tmp_path):
    # The other side of the same rule: an executor click that
    # could NOT verify itself does not count as done, and the
    # reason is said plainly instead of swallowed.
    built = _build(tmp_path)
    monkeypatch.setattr(gnd, "click_element",
                        _fake_click_ok(False, "nothing changed"))
    result = gnd.click_picked(built, 1, app="notepad", switches=ON)
    assert result["ok"] is False
    assert result["verified"] is False
    assert "could not verify" in result["note"]


def test_look_at_the_screen_lists(tmp_path):
    assert gnd.parse_ground_request(
        "look at the screen and tell me what you see") == (
            "list", None, None)


def test_pick_forgiving_phrasing():
    # Forgiving (Nov 14): politeness around the pick lands,
    # and the verb may sit anywhere in the turn.
    assert gnd.parse_ground_request(
        "can you click number 3 in notepad please") == (
            "pick", 3, "notepad")
    assert gnd.parse_ground_request(
        "click the save button in notepad please") == (
            "pick", "save", "notepad")
    assert gnd.parse_ground_request(
        "hey, press element 2") == ("pick", 2, None)
    # A negation before the verb refuses it.
    assert gnd.parse_ground_request("don't click number 3") is None
    assert gnd.parse_ground_request(
        "don't click the save button") is None
    # "click here to read more" is not a pick: no number,
    # no button or element named.
    assert gnd.parse_ground_request(
        "click here to read more") is None


class _FakeCoordType:
    SCREEN = 0


def _fake_gi(monkeypatch):
    """A stub gi.repository.Atspi with a two-button desktop."""
    import types

    gi = types.ModuleType("gi")
    repo = types.ModuleType("gi.repository")

    class _Component:
        def __init__(self, box):
            self._box = box

        def get_position(self, _kind):
            return (self._box[0], self._box[1])

        def get_size(self):
            return (self._box[2], self._box[3])

    class _Node:
        def __init__(self, name, role, box=None, children=()):
            self._name = name
            self._role = role
            self._box = box
            self._children = list(children)

        def get_child_count(self):
            return len(self._children)

        def get_child_at_index(self, i):
            return self._children[i]

        def get_name(self):
            return self._name

        def get_role_name(self):
            return self._role

        def get_component(self):
            return _Component(self._box) if self._box else None

    class _Atspi:
        CoordType = _FakeCoordType

        @staticmethod
        def get_desktop(_n):
            return _Node("", "frame", None, [
                _Node("Save", "push button", (100, 80, 100, 20)),
                _Node("Cancel", "push button", (220, 80, 100, 20)),
            ])

    gi.require_version = lambda *a: None
    repo.Atspi = _Atspi
    gi.repository = repo
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repo)


def test_atspi_detector_refuses_plainly_without_pyatspi(
        monkeypatch, tmp_path):
    # No gi module at all: a plain refusal naming the missing
    # piece, not a crash and not a pretend.
    monkeypatch.delitem(sys.modules, "gi", raising=False)
    monkeypatch.delitem(sys.modules, "gi.repository", raising=False)
    detector = gnd.AtspiDetector()
    result = detector.detect(str(tmp_path / "shot.png"))
    assert result["ok"] is False
    assert "accessibility tree" in result["error"]
    assert "not installed" in result["error"]


def test_atspi_detector_reads_a_fake_tree(monkeypatch, tmp_path):
    _fake_gi(monkeypatch)
    detector = gnd.AtspiDetector()
    result = detector.detect(str(tmp_path / "shot.png"))
    assert result["ok"] is True
    names = [e["name"] for e in result["elements"]]
    assert names == ["Save", "Cancel"]
    assert result["elements"][0]["bbox"] == (100, 80, 200, 100)
    assert result["elements"][0]["kind"] == "push button"


def test_default_detector_is_atspi_on_linux():
    # On this (Linux) machine the module default is the AT-SPI
    # detector — before the K/S/M fix there was no Linux
    # detector at all and grounding refused on Linux outright.
    detector = gnd._default_detector()
    assert isinstance(detector, gnd.AtspiDetector)


def test_matched_turn_never_falls_through_on_ground_failure(monkeypatch):
    # A screen request whose ground() raises must still answer
    # plainly — the old outer except returned None, silently
    # handing the turn to ordinary chat, which would answer
    # about the screen without ever looking at it.
    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(gnd, "ground", _boom)
    reply = gnd.handle_chat_turn(
        "what is on the screen", switches={"app_control": True})
    assert reply is not None
    assert "screen request" in reply


def test_unmatched_turn_still_falls_through(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(gnd, "ground", _boom)
    assert gnd.handle_chat_turn(
        "hello there", switches={"app_control": True}) is None


def test_desktop_click_passes_a_witness(monkeypatch):
    # The grounded click goes through the desktop executor, and
    # the executor only trusts blind input with a screen-change
    # witness — the click caller must hand it in, like the plan
    # steps and the chat door do.
    from tools import desktop as desk
    from tools import watch_learn as wl

    seen = {}

    def _fake_execute(step, switches=None, allowlist_base=None,
                      job_id=None, capture=None, invoked=False):
        seen["capture"] = capture
        seen["step"] = step
        return {"ok": True, "tool": "app_control",
                "needs_you": False, "verified": True,
                "read_back": "clicked Save; the screen changed "
                             "afterwards.",
                "note": "clicked Save"}

    monkeypatch.setattr(desk, "execute_app_step", _fake_execute)
    result = gnd._desktop_click(
        BOXES[0], app="notepad",
        switches={"master": True,
                  "app_control": True})
    assert result["ok"] is True
    assert seen["capture"] is wl.capture_screen_hash
    assert seen["step"]["action"] == "click"
