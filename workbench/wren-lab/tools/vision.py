"""Built-in vision for Wren PC (V15, #16).

Two halves:
(a) Wire the existing VLM runner (brain.generate_vision /
runner.generate_vision) to a "Describe this picture" call —
the runner, the mmproj handling, and the switch gating already
exist; this module is the one-call wrapper.
(b) Built-in analyse in the honest PC form: dominant colours
via PIL, OCR via tesseract when it is installed (plainly
reported as unavailable when it is not), and no face count
when OpenCV is missing — the gaps are reported, never filled
in by guessing. NOT ML Kit (Android-only).

Matters most for blind users: describe only what was actually
seen, never guessed. Every result says which engine produced
it, so the owner can tell a VLM description from a built-in
one.

Stdlib + PIL only. Never raises.
"""

import csv
import io
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

try:
    from PIL import Image
except Exception:  # PIL missing — colours report unavailable
    Image = None

BASE = Path(__file__).resolve().parent.parent


def _builtin_allowed(switches):
    """Whether the built-in half (colours, OCR) may run
    (audit gap W2 — the vision_builtin switch). An explicit
    switches dict decides; None reads the live switches file
    (default ON when the file or key is missing, matching the
    switch default). Never raises."""
    if switches is not None:
        return bool(switches.get("vision_builtin", True))
    try:
        data = json.loads((BASE / "self" / "switches.json").read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return True
    if not isinstance(data, dict):
        return True
    return bool(data.get("vision_builtin", True))


def dominant_colours(image_path, n=5):
    """The most common colours in the picture, as hex strings.
    Returns [] when the picture cannot be read."""
    if Image is None:
        return []
    try:
        img = Image.open(image_path).convert("RGB")
        img.thumbnail((120, 120))
        colours = img.getcolors(maxcolors=120 * 120) or []
        colours.sort(reverse=True)
        out = []
        for _count, (r, g, b) in colours:
            hexcol = "#%02x%02x%02x" % (r, g, b)
            if hexcol not in out:
                out.append(hexcol)
            if len(out) >= n:
                break
        return out
    except Exception:
        return []


def ocr_text(image_path):
    """Text in the picture via tesseract, or "" when tesseract
    is not installed — reported by ocr_available(), never faked."""
    if shutil.which("tesseract") is None:
        return ""
    try:
        proc = subprocess.run(
            ["tesseract", str(image_path), "stdout", "--psm", "6"],
            capture_output=True, text=True, timeout=60)
    except Exception:
        return ""
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def ocr_words(image_path):
    """OCR with per-word confidence (Stage 2 S5, blind modes).

    Runs tesseract in TSV mode and returns one row per word:

    {"ok": True, "words": [{"text", "conf", "block", "par",
    "line", "left", "top", "width", "height"}], "error": None}

    ``conf`` is tesseract's 0-100 word confidence, or None when
    tesseract reports -1 (it could not score the word). Words
    are in reading order (block, paragraph, line). ``ocr_text``
    stays as the plain-text path — this is the confidence path
    blind modes need, so a low-confidence word is never handed
    to the owner as if it were read clearly. Never raises:
    a missing file, a missing tesseract, or a failed run
    returns {"ok": False, "words": [], "error": <plain words>}.
    """
    path = Path(image_path)
    if not path.is_file():
        return {"ok": False, "words": [],
                "error": "I could not find that picture file: %s"
                         % path}
    if shutil.which("tesseract") is None:
        return {"ok": False, "words": [],
                "error": "Tesseract is not installed, so I cannot "
                         "read text out of pictures on this PC."}
    try:
        result = subprocess.run(
            ["tesseract", str(path), "stdout", "--psm", "6", "tsv"],
            capture_output=True, text=True, timeout=120)
    except Exception:
        return {"ok": False, "words": [],
                "error": "Reading that picture took too long, or "
                         "tesseract could not run — I did not read "
                         "it."}
    if result.returncode != 0:
        return {"ok": False, "words": [],
                "error": "Tesseract could not read that picture."}
    words = []
    try:
        reader = csv.DictReader(io.StringIO(result.stdout),
                                delimiter="\t",
                                quoting=csv.QUOTE_NONE)
        for row in reader:
            if (row.get("level") or "").strip() != "5":
                continue
            text = (row.get("text") or "").strip()
            if not text:
                continue
            try:
                conf = float(row.get("conf") or -1)
            except ValueError:
                conf = -1
            words.append({
                "text": text,
                "conf": None if conf < 0 else conf,
                "block": _tsv_int(row.get("block_num")),
                "par": _tsv_int(row.get("par_num")),
                "line": _tsv_int(row.get("line_num")),
                "left": _tsv_int(row.get("left")),
                "top": _tsv_int(row.get("top")),
                "width": _tsv_int(row.get("width")),
                "height": _tsv_int(row.get("height")),
            })
    except Exception:
        return {"ok": False, "words": [],
                "error": "Tesseract's answer was not in the shape "
                         "I expected, so I did not trust it."}
    return {"ok": True, "words": words, "error": None}


def _tsv_int(value):
    """One TSV integer cell, or 0 when it is missing or junk."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def ocr_available():
    return shutil.which("tesseract") is not None


def face_count_available():
    """True only when OpenCV is importable. No detector, no
    face count — the honest PC rule."""
    try:
        import cv2  # noqa: F401
        return True
    except Exception:
        return False


def analyse(image_path, engine="builtin", switches=None):
    """Built-in analysis of a picture. Returns {"colours",
    "ocr", "faces", "notes"} — faces is None when no detector
    exists, and the notes say so plainly. Never guesses.
    With the vision_builtin switch OFF, colours and OCR are
    skipped and the notes say so plainly (the VLM half is a
    separate switch and is untouched)."""
    path = Path(image_path)
    if not path.is_file():
        return {"colours": [], "ocr": "", "faces": None,
                "notes": ["%s is not a picture I can open." % path]}
    if not _builtin_allowed(switches):
        return {"colours": [], "ocr": "", "faces": None,
                "notes": ["Built-in vision is off — the "
                          "vision_builtin switch is OFF, so I did " "not read colours or text from this " "picture. Turn built-in vision on in the Switches tab to read pictures."]}
    colours = dominant_colours(path)
    ocr = ocr_text(path) if ocr_available() else ""
    notes = []
    if not colours:
        notes.append("I could not read the colours in this picture.")
    if not ocr_available():
        notes.append("No OCR available — tesseract is not installed, so I cannot read text in pictures.")
    elif not ocr:
        notes.append("No text found in the picture.")
    if not face_count_available():
        notes.append("No face detection available — OpenCV is not installed, so I cannot count faces.")
    return {"colours": colours, "ocr": ocr, "faces": None, "notes": notes}


def describe_with_vlm(prompt, image_path, models_dir=None):
    """The VLM half: ask the vision model to describe a picture.
    Returns {"ok", "text", "error"}. The vision_vlm switch and
    the runner gate it — when no vision model is loaded, the
    error says so plainly."""
    try:
        from tools import brain
    except Exception as e:
        return {"ok": False, "text": "", "error": "the brain could not be loaded (%s)." % e}
    try:
        result = brain.generate_vision(prompt, str(image_path),
                                       models_dir=models_dir)
    except Exception as e:
        return {"ok": False, "text": "", "error": "the vision call failed (%s)." % e}
    if isinstance(result, dict) and result.get("ok"):
        return {"ok": True, "text": result.get("text") or "", "error": ""}
    err = ""
    if isinstance(result, dict):
        err = result.get("error") or ""
    return {"ok": False, "text": "",
            "error": err or "no vision model is loaded — load a vision slot first."}


def describe_element(image_path, bbox, models_dir=None):
    """The captioner leg (Stage 3 S3-5): describe ONE user-
    interface element, in a few words, with the vision model.

    Crops ``bbox`` (left, top, right, bottom) out of the
    screenshot and asks Qwen2.5-VL — the vision model already
    on disk — what it is, through describe_with_vlm. The crop
    is a temp file, deleted afterwards. Returns {"ok", "text",
    "error"}: when no vision model is loaded the error says so
    plainly, and the element keeps its name and OCR text
    instead. Never raises."""
    if Image is None:
        return {"ok": False, "text": "",
                "error": "I cannot crop that element — Pillow is "
                         "not installed here."}
    try:
        left, top, right, bottom = [int(v) for v in bbox]
    except Exception:
        return {"ok": False, "text": "",
                "error": "that element has no box I can crop."}
    if right <= left or bottom <= top:
        return {"ok": False, "text": "",
                "error": "that element has no box I can crop."}
    try:
        img = Image.open(image_path)
    except Exception:
        return {"ok": False, "text": "",
                "error": "I could not open that screenshot."}
    tmp = None
    try:
        crop = img.crop((left, top, right, bottom))
        tmp = tempfile.NamedTemporaryFile(
            suffix=".png", delete=False)
        tmp.close()
        crop.save(tmp.name, "PNG")
        return describe_with_vlm(
            "In a few words, what is this user-interface element? "
            "Only what you can actually see.",
            tmp.name, models_dir=models_dir)
    except Exception as e:
        return {"ok": False, "text": "",
                "error": "the captioner failed (%s)."
                         % e.__class__.__name__}
    finally:
        if tmp is not None:
            try:
                Path(tmp.name).unlink(missing_ok=True)
            except Exception:
                pass


def describe_picture(image_path, prompt="Describe this picture in plain words, only what you can actually see.",
                     models_dir=None, use_vlm=True, switches=None):
    """Describe a picture for the owner: built-in analysis first
    (colours, OCR), then the VLM when it is available and wanted.
    Returns plain text the owner can read aloud — for a blind
    user, only what was actually seen, never guessed. The
    built-in half follows the vision_builtin switch (OFF skips
    colours and OCR with a plain line); the VLM half follows
    use_vlm and the vision_vlm switch at the caller."""
    built = analyse(image_path, switches=switches)
    lines = []
    if built["colours"]:
        lines.append("Colours in the picture: %s." % ", ".join(built["colours"]))
    if built["ocr"]:
        lines.append("Text in the picture: %s" % built["ocr"])
    for note in built["notes"]:
        lines.append(note)
    if use_vlm:
        vlm = describe_with_vlm(prompt, image_path, models_dir=models_dir)
        if vlm["ok"] and vlm["text"]:
            lines.append("The vision model says: %s" % vlm["text"])
        else:
            lines.append("Vision model: %s" % vlm["error"])
    if not lines:
        return "I could not describe that picture."
    return "\n".join(lines)
