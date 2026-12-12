"""Tests for V36 verify-after-grounding (tools/grounding.py):
when a click ran but the read-back could not verify it,
click_picked re-grounds ONCE from a fresh list and tries the
same number/name again, instead of pressing on blindly. The
sandbox has no real screen — the fresh list is injected via
rebuild_fn, and live proof stays device-gated; what is proven
here is the logic: one re-ground, never two, and a failure
that says so plainly.

Fixtures mirror tests/test_grounding.py (a known screenshot,
three drawn boxes, a fake detector over it).
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from PIL import Image, ImageDraw, ImageFont

from tools import grounding as gnd

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

BOXES = [
    {"kind": "Button", "name": "Save",
     "bbox": (60, 60, 220, 120)},
    {"kind": "Button", "name": "Cancel",
     "bbox": (300, 60, 480, 120)},
    {"kind": "TextBox", "name": "Search",
     "bbox": (60, 180, 360, 240)},
]


def _screenshot(tmp_path):
    path = tmp_path / "screen.png"
    img = Image.new("RGB", (800, 400), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(FONT, 32)
    except Exception:
        font = ImageFont.load_default()
    for box in BOXES:
        left, top, right, bottom = box["bbox"]
        draw.rectangle([left, top, right, bottom],
                       outline="#c0c0c0", width=2)
        draw.text((left + 12, top + 12), box["name"],
                  fill="black", font=font)
    img.save(str(path), "PNG")
    return str(path)


class FakeDetector:
    name = "fake-detector"

    def detect(self, screenshot_path):
        return {"ok": True,
                "elements": [dict(BOXES[2]), dict(BOXES[1]),
                             dict(BOXES[0])],
                "error": ""}


def _caption_stub(image_path, element):
    return {"ok": True,
            "text": "a %s called %s" % (
                element.get("kind", "element").lower(),
                element.get("name") or "thing"),
            "error": ""}


def _build(tmp_path):
    return gnd.build_element_list(
        _screenshot(tmp_path), detector=FakeDetector(),
        caption_fn=_caption_stub)


def test_reground_once_after_a_failed_verify(tmp_path):
    # First read-back says the click did not land; the fresh
    # list shows it did on the second try. Two clicks, one
    # re-ground, and the result counts as done.
    built = _build(tmp_path)
    clicks = []
    verifies = []

    def click_fn(element, centre, app):
        clicks.append(centre)
        return {"ok": True, "verified": True, "note": "clicked"}

    def verify_fn(element, app):
        verifies.append(element["name"])
        if len(verifies) == 1:
            return {"verified": False, "read_back": "still there."}
        return {"verified": True, "read_back": "Save is gone."}

    result = gnd.click_picked(
        built, 1, click_fn=click_fn, verify_fn=verify_fn,
        rebuild_fn=lambda: _build(tmp_path))
    assert result["ok"] is True
    assert result["verified"] is True
    assert result["regrounded"] is True
    assert "Re-grounded once" in result["note"]
    assert clicks == [(140, 90), (140, 90)]
    assert verifies == ["Save", "Save"]


def test_still_unverified_after_the_one_reground_is_a_failure(
        tmp_path):
    # The re-ground ran and the second click still did not
    # verify: a failure that says so, and no third try.
    built = _build(tmp_path)
    clicks = []
    rebuilds = []

    def click_fn(element, centre, app):
        clicks.append(centre)
        return {"ok": True, "verified": True, "note": "clicked"}

    result = gnd.click_picked(
        built, 1, click_fn=click_fn,
        verify_fn=lambda el, app: {"verified": False,
                                   "read_back": "still there."},
        rebuild_fn=lambda: (rebuilds.append(1), _build(tmp_path))[1])
    assert result["ok"] is False
    assert result["verified"] is False
    assert result["regrounded"] is True
    assert "re-grounded once" in result["note"].lower()
    assert "could not verify" in result["note"]
    assert len(clicks) == 2
    assert len(rebuilds) == 1


def test_no_reground_when_the_first_verify_passes(tmp_path):
    built = _build(tmp_path)
    clicks = []
    rebuilds = []

    def click_fn(element, centre, app):
        clicks.append(centre)
        return {"ok": True, "verified": True, "note": "clicked"}

    result = gnd.click_picked(
        built, 1, click_fn=click_fn,
        verify_fn=lambda el, app: {"verified": True,
                                   "read_back": "Save is gone."},
        rebuild_fn=lambda: (rebuilds.append(1), _build(tmp_path))[1])
    assert result["ok"] is True
    assert result["regrounded"] is False
    assert clicks == [(140, 90)]
    assert rebuilds == []


def test_no_reground_when_the_click_never_ran(tmp_path):
    # A refused click is not a verify failure: one attempt,
    # no re-ground.
    built = _build(tmp_path)
    clicks = []
    rebuilds = []

    def click_fn(element, centre, app):
        clicks.append(centre)
        return {"ok": False, "note": "the app refused the click."}

    result = gnd.click_picked(
        built, 1, click_fn=click_fn,
        verify_fn=lambda el, app: {"verified": True,
                                   "read_back": "Save is gone."},
        rebuild_fn=lambda: (rebuilds.append(1), _build(tmp_path))[1])
    assert result["ok"] is False
    assert result["regrounded"] is False
    assert clicks == [(140, 90)]
    assert rebuilds == []


def test_no_reground_when_the_pick_itself_fails(tmp_path):
    built = _build(tmp_path)
    rebuilds = []
    result = gnd.click_picked(
        built, 9, click_fn=lambda e, c, a: {"ok": True},
        verify_fn=lambda el, app: {"verified": True,
                                   "read_back": "x"},
        rebuild_fn=lambda: (rebuilds.append(1), _build(tmp_path))[1])
    assert result["ok"] is False
    assert result["regrounded"] is False
    assert rebuilds == []


def test_reground_uses_the_fresh_list_not_the_stale_one(tmp_path):
    # The element moved between the two reads: the fresh list
    # has Save at a new box, and the second click aims at the
    # NEW centre — never the stale one.
    built = _build(tmp_path)
    moved = [{"kind": "Button", "name": "Save", "number": 1,
              "bbox": (400, 300, 560, 360)},
             {"kind": "Button", "name": "Cancel", "number": 2,
              "bbox": (300, 60, 480, 120)}]
    clicks = []
    verifies = []

    def click_fn(element, centre, app):
        clicks.append(centre)
        return {"ok": True, "verified": True, "note": "clicked"}

    def verify_fn(element, app):
        verifies.append(element["name"])
        if len(verifies) == 1:
            return {"verified": False, "read_back": "still there."}
        return {"verified": True, "read_back": "Save is gone."}

    fresh = {"ok": True, "elements": moved, "screenshot": "",
             "detector": "fake-detector"}
    result = gnd.click_picked(
        built, 1, click_fn=click_fn, verify_fn=verify_fn,
        rebuild_fn=lambda: fresh)
    assert result["ok"] is True
    assert result["regrounded"] is True
    assert clicks == [(140, 90), (480, 330)]
    assert result["centre"] == (480, 330)


def test_executor_path_regrounds_on_its_own_unverified_click(
        tmp_path, monkeypatch):
    # No separate verifier: the executor's own verified flag
    # is the read-back. First click unverified, second
    # verified — the re-ground counts it as done.
    built = _build(tmp_path)
    calls = []

    def fake_click(element, app=None, switches=None, **kw):
        calls.append(element["name"])
        verified = len(calls) == 2
        return {"ok": True, "centre": (140, 90),
                "verified": verified,
                "read_back": "Save is pressed" if verified
                else "nothing changed"}

    monkeypatch.setattr(gnd, "click_element", fake_click)
    result = gnd.click_picked(
        built, 1, app="notepad",
        rebuild_fn=lambda: _build(tmp_path))
    assert result["ok"] is True
    assert result["verified"] is True
    assert result["regrounded"] is True
    assert calls == ["Save", "Save"]


def test_a_failed_rebuild_is_a_plain_failure_not_a_blind_retry(
        tmp_path):
    built = _build(tmp_path)
    clicks = []

    def click_fn(element, centre, app):
        clicks.append(centre)
        return {"ok": True, "verified": True, "note": "clicked"}

    result = gnd.click_picked(
        built, 1, click_fn=click_fn,
        verify_fn=lambda el, app: {"verified": False,
                                   "read_back": "still there."},
        rebuild_fn=lambda: {"ok": False,
                            "error": "no screen to read."})
    assert result["ok"] is False
    assert result["regrounded"] is False
    assert "could not verify" in result["note"]
    assert "re-ground" in result["note"]
    assert clicks == [(140, 90)]
