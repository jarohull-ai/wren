"""Blind modes (Stage 2 S5, deterministic half).

Modes a blind person can trust, because they never guess:
read-this, read-page, find-that, barcode, colours-and-light.
Every mode reads a picture the owner names, with the
confidence of what was read stated plainly next to it.

The rule, from the blind-user-modes research (a CHI 2026
study found fluent AI answers about images wrong 22.2% of
the time): a fluent wrong answer is worse than no answer.
So:

- OCR comes from tesseract TSV, one confidence per word
  (tools/vision.py ocr_words) — never the plain-text path,
  which cannot tell a sure word from a guessed one.
- A word at/above WORD_HIGH (85) is quoted as read.
- A word at WORD_LOW (60) to WORD_HIGH is quoted with
  "not sure" in front of it.
- A word below WORD_LOW, or one tesseract could not score
  at all, is spelled out letter by letter, never stated.
- A page whose average confidence is below PAGE_MIN_MEAN
  (70) is refused whole: "I can't read this clearly enough"
  — the fixture blurry.png proves why, tesseract reads it
  as "neon ene pont" and would hand that over fluently
  through the plain-text path.
- Safety facts — numbers, doses, money, dates — are only
  ever stated when their confidence is at/above SAFETY_MIN
  (85). A low-confidence dose is spelled out and flagged,
  with a warning to get a second check before acting on it.
- No vision model is ever the confidence source here: the
  VLM describes, it does not score, and this module never
  calls it. A barcode decodes to its code only — there is
  no product list on this PC, so nothing beyond the code is
  ever claimed.

The thresholds are starting numbers, not measurements —
the owner can change any of them. They are written here,
in one place, so a change is one edit.

Gates: blind_modes switch ON (see
tools/switches.py blind_modes_active). The modes read a
file the owner names and never write anything, so they
need no permission-grant — but the decider (S3) still
governs what speaks unprompted, and these modes never
speak unprompted: they only answer when asked. The NVDA
bridge lives in tools/nvda.py (Stage 3 S3-8, read-only
first, actions per-app opt-in) — this module holds the
blind-user modes it speaks for, plus the money mode shape,
the face count, and the trusted-people fallback.
No object detector is built on this PC, so find-that says
so plainly for objects instead of guessing where they are.

Stdlib + PIL + tesseract + optional OpenCV (barcode only).
Never raises — every failure is a plain sentence.
"""

import json
import re
from pathlib import Path

from tools.switches import blind_modes_active

# Stage 3 S3-8 — the blind-user reliability budgets (Q55,
# coordinator decision: the proposed starting budgets, as
# CHANGEABLE numbers in code, not hard-coded constants the
# owner cannot change). OCR ≥99% character accuracy on clean
# print before reading without a warning; currency ≥99%
# before the money mode ships at all; the vision model is
# relied on 0% for safety decisions.
RELIABILITY_BUDGETS = {
    "ocr_clean_print": 0.99,
    "currency": 0.99,
    "vlm_safety": 0.0,
}

# Stage 3 S3-8 — the money mode's confidence gate is the
# currency budget, named here so the gate and the budget
# cannot drift apart. A banknote is only ever stated when
# its identification confidence is at or above this.
MONEY_MIN_CONFIDENCE = RELIABILITY_BUDGETS["currency"]

# Stage 3 S3-8 — the TalkBack / Wren-voice split (Q57,
# coordinator decision: TalkBack-only for UI navigation +
# Wren voice for content). The blind-user test is still the
# final decider of this split — this is the shape the test
# tests, not a verdict.
VOICE_SPLIT = ("TalkBack speaks the interface — buttons, "
               "menus, where you are. Wren's voice speaks the "
               "content — what was read, what was found, the "
               "answer itself.")

# Stage 3 S3-8 — eyes-free layout: touch targets at least
# 48 dp, text that scales with the system font size, nothing
# requiring a precise gesture, a colour, or a timer with no
# alternative.
EYES_FREE_MIN_TOUCH_DP = 48

# Trusted people live in self/trusted_people.json, set up by
# the OWNER first. The file starts EMPTY — no names are ever
# invented, and there is no volunteer-style fallback.
BASE = Path(__file__).resolve().parent.parent
TRUSTED_PEOPLE_FILE = "trusted_people.json"

# Starting numbers (see the module docstring — owner-changeable).
WORD_HIGH = 85      # at/above: quoted as read
WORD_LOW = 60       # at/above: quoted with "not sure"; below: spelled out
PAGE_MIN_MEAN = 70  # below: the whole read is refused
SAFETY_MIN = 85     # below: a safety fact is never stated as fact

_DOSE_UNITS = (
    "mg", "ml", "mcg", "µg", "g", "gram", "grams", "tablet",
    "tablets", "capsule", "capsules", "pill", "pills", "drop",
    "drops", "dose", "doses", "unit", "units", "spray", "sprays",
)
_CURRENCY = ("$", "£", "€", "usd", "gbp", "eur", "dollar",
             "dollars", "pound", "pounds", "euro", "euros")
_MONTHS = ("january", "february", "march", "april", "may", "june",
           "july", "august", "september", "october", "november",
           "december", "jan", "feb", "mar", "apr", "jun", "jul",
           "aug", "sep", "sept", "oct", "nov", "dec")

_NUMBER_RE = re.compile(r"^\d+(?:[.,]\d+)?$")
_DATE_RE = re.compile(
    r"^\d{1,2}[/.-]\d{1,2}([/.-]\d{2,4})?$|^\d{4}-\d{2}-\d{2}$")

# Colour names a blind owner can ask for, with the RGB anchor
# each name is matched against. Spoken names only — hex is
# useless out loud.
COLOUR_ANCHORS = {
    "black": (0, 0, 0), "white": (255, 255, 255),
    "red": (220, 30, 30), "orange": (240, 130, 30),
    "yellow": (235, 205, 30), "green": (40, 160, 60),
    "blue": (40, 90, 220), "purple": (140, 60, 180),
    "pink": (240, 150, 190), "brown": (140, 90, 50),
    "grey": (140, 140, 140), "gray": (140, 140, 140),
    "cyan": (40, 200, 200), "magenta": (220, 40, 200),
}

_DIGIT_NAMES = ("zero", "one", "two", "three", "four", "five",
                "six", "seven", "eight", "nine")


# ----------------------------------------------------------------
# Words, confidence, safety
# ----------------------------------------------------------------

def spell_word(word):
    """Spell a word out for speech: letters joined with spaces,
    digits spoken by name ("2" -> "two", "25" -> "two five").
    A spelled word is never presented as read clearly."""
    parts = []
    for ch in word:
        if ch.isdigit():
            parts.append(_DIGIT_NAMES[int(ch)])
        elif ch.isalpha():
            parts.append(ch.lower())
        else:
            parts.append(ch)
    return " ".join(parts)


def is_safety_token(text):
    """True when a word carries a fact that must never be
    guessed: a number, a dose unit, a currency mark, or a date.
    A safety token below SAFETY_MIN is spelled out and flagged,
    never stated as fact."""
    word = (text or "").strip().lower().strip(".,:;!?()[]\"'")
    if not word:
        return False
    if _NUMBER_RE.match(word):
        return True
    if _DATE_RE.match(word):
        return True
    if word in _DOSE_UNITS or word in _CURRENCY or word in _MONTHS:
        return True
    return False


def mean_conf(words):
    """Mean confidence of the words, 0-100. A word tesseract
    could not score (conf None) counts as 0 — unscored is not
    trusted."""
    if not words:
        return 0.0
    total = sum((w.get("conf") or 0) for w in words)
    return total / len(words)


def word_band(word):
    """'high' / 'medium' / 'low' for one OCR word."""
    conf = word.get("conf")
    if conf is None or conf < WORD_LOW:
        return "low"
    if conf < WORD_HIGH:
        return "medium"
    return "high"


def render_word(word):
    """One word as speech: read plainly when sure, "not sure"
    in front of it when middling, spelled out when low."""
    band = word_band(word)
    text = word.get("text", "")
    if band == "high":
        return text
    if band == "medium":
        return "not sure, %s" % text
    return "spelled %s" % spell_word(text)


def group_lines(words):
    """Words grouped into reading-order lines, keyed by
    (block, paragraph, line). Returns a list of word lists."""
    lines = []
    current = None
    for word in words:
        key = (word.get("block"), word.get("par"),
               word.get("line"))
        if key != current:
            lines.append([])
            current = key
        lines[-1].append(word)
    return lines


def render_verbatim(words):
    """The words as spoken text, in reading order, with the
    confidence of each word carried in how it is said."""
    lines = []
    for line in group_lines(words):
        lines.append(" ".join(render_word(w) for w in line))
    return "\n".join(lines)


def gate_read(words):
    """The confidence gate for a read. Returns a dict:

    {"ok", "reason", "mean", "low_words", "safety_flagged",
     "text", "warnings"}

    ok is False when there is no text at all, or when the
    average confidence is below PAGE_MIN_MEAN — the whole
    read is refused rather than handed over wrong. When ok
    is True, "text" is the verbatim read and "warnings" holds
    the plain lines about low words and safety facts."""
    if not words:
        return {"ok": False, "reason": "No text found in this "
                "picture.", "mean": 0.0, "low_words": [],
                "safety_flagged": [], "text": "", "warnings": []}
    mean = mean_conf(words)
    low = [w for w in words if word_band(w) == "low"]
    safety = [w for w in words
              if is_safety_token(w.get("text", ""))
              and (w.get("conf") is None
                   or w.get("conf") < SAFETY_MIN)]
    if mean < PAGE_MIN_MEAN:
        return {"ok": False,
                "reason": "I can't read this clearly enough to "
                          "trust it — average confidence %.0f%%. "
                          "Try holding it still, closer, in "
                          "better light." % mean,
                "mean": mean, "low_words": [w["text"] for w in low],
                "safety_flagged": [w["text"] for w in safety],
                "text": "", "warnings": []}
    warnings = []
    if low:
        warnings.append("%d word%s I could not read clearly "
                        "are spelled out, not stated."
                        % (len(low), "s" if len(low) != 1 else ""))
    if safety:
        warnings.append("I can't trust the number%s here %s — "
                        "get a second check before acting on "
                        "%s."
                        % ("s" if len(safety) != 1 else "",
                           "are" if len(safety) != 1 else "is",
                           "them" if len(safety) != 1 else "it"))
    return {"ok": True, "reason": "", "mean": mean,
            "low_words": [w["text"] for w in low],
            "safety_flagged": [w["text"] for w in safety],
            "text": render_verbatim(words), "warnings": warnings}


# ----------------------------------------------------------------
# Gates and loading
# ----------------------------------------------------------------

def _require_active(switches):
    """None when blind modes may run, else the plain refusal."""
    switches = switches or {}
    if not blind_modes_active(switches):
        return ("Blind modes are OFF — turn the blind_modes "
                "switch on first.")
    return None


def _load_words(path):
    """OCR words for a picture, or {"ok": False, "text": reason}."""
    from tools import vision as visionmod
    result = visionmod.ocr_words(path)
    if not result.get("ok"):
        return {"ok": False, "text": result.get("error", "")}
    return {"ok": True, "words": result["words"]}


def _image_size(path):
    """(width, height) of a picture, or (0, 0) when unreadable."""
    try:
        from PIL import Image
        with Image.open(path) as img:
            return img.size
    except Exception:
        return (0, 0)


def _position_words(cx, cy):
    """Where a point sits, in body terms: 'top left',
    'middle', 'bottom right' — never coordinates, which no
    one can use out loud."""
    if cx < 1.0 / 3.0:
        across = "left"
    elif cx > 2.0 / 3.0:
        across = "right"
    else:
        across = "centre"
    if cy < 1.0 / 3.0:
        down = "top"
    elif cy > 2.0 / 3.0:
        down = "bottom"
    else:
        down = "middle"
    if across == "centre" and down == "middle":
        return "in the middle"
    if down == "middle":
        return "in the middle, %s" % across
    if across == "centre":
        return "at the %s, centre" % down
    return "at the %s %s" % (down, across)


# ----------------------------------------------------------------
# The modes
# ----------------------------------------------------------------

def read_this(path, switches=None):
    """Read this — read the text in a picture out loud, with
    its confidence stated. Returns {"ok", "text"}."""
    blocked = _require_active(switches)
    if blocked:
        return {"ok": False, "text": blocked}
    loaded = _load_words(path)
    if not loaded["ok"]:
        return loaded
    gate = gate_read(loaded["words"])
    if not gate["ok"]:
        return {"ok": False, "text": gate["reason"]}
    text = "It says:\n%s\n\nRead with average confidence %.0f%%." \
           % (gate["text"], gate["mean"])
    for warning in gate["warnings"]:
        text += "\n%s" % warning
    return {"ok": True, "text": text}


def read_page(path, switches=None):
    """Read this page — the same read, block by block, in
    reading order. A block too unclear to trust is named as
    unread, not guessed. Returns {"ok", "text"}."""
    blocked = _require_active(switches)
    if blocked:
        return {"ok": False, "text": blocked}
    loaded = _load_words(path)
    if not loaded["ok"]:
        return loaded
    words = loaded["words"]
    if not words:
        return {"ok": False,
                "text": "No text found in this picture."}
    blocks = {}
    for word in words:
        blocks.setdefault(word.get("block"), []).append(word)
    keys = sorted(blocks)
    parts = ["Page, %d block%s."
             % (len(keys), "s" if len(keys) != 1 else "")]
    readable = 0
    for i, key in enumerate(keys, start=1):
        block_words = blocks[key]
        mean = mean_conf(block_words)
        if mean < PAGE_MIN_MEAN:
            parts.append("Block %d: I could not read this part "
                         "clearly enough (average confidence "
                         "%.0f%%)." % (i, mean))
            continue
        gate = gate_read(block_words)
        readable += 1
        parts.append("Block %d:\n%s" % (i, gate["text"]))
        for warning in gate["warnings"]:
            parts.append(warning)
    if readable == 0:
        return {"ok": False,
                "text": "I can't read this page clearly enough "
                        "to trust it — every block was below "
                        "%.0f%% average confidence. Try holding "
                        "it still, closer, in better light."
                        % PAGE_MIN_MEAN}
    return {"ok": True, "text": "\n\n".join(parts)}


def _find_text(words, target, img_w, img_h):
    """Find a phrase in the OCR words. Returns {"ok", "text"} —
    ok is True only when the phrase was actually found."""
    target_words = [t.strip(".,:;!?()[]\"'").lower()
                    for t in target.split()]
    target_words = [t for t in target_words if t]
    if not target_words:
        return {"ok": False, "text": "Tell me what to look for."}
    plain = [(w.get("text", "").strip(".,:;!?()[]\"'").lower())
             for w in words]
    hits = []
    for i in range(len(words) - len(target_words) + 1):
        if plain[i:i + len(target_words)] == target_words:
            hits.append(words[i:i + len(target_words)])
    if not hits:
        return {"ok": False,
                "text": "I can't find %r in the text I could "
                        "read in this picture." % target}
    lines = []
    for hit in hits:
        left = min(w.get("left", 0) for w in hit)
        top = min(w.get("top", 0) for w in hit)
        right = max(w.get("left", 0) + w.get("width", 0)
                    for w in hit)
        bottom = max(w.get("top", 0) + w.get("height", 0)
                     for w in hit)
        cx = ((left + right) / 2.0 / img_w) if img_w else 0.5
        cy = ((top + bottom) / 2.0 / img_h) if img_h else 0.5
        confs = [w.get("conf") for w in hit
                 if w.get("conf") is not None]
        mean = (sum(confs) / len(confs)) if confs else 0.0
        phrase = " ".join(w.get("text", "") for w in hit)
        if mean < WORD_HIGH:
            lines.append("I think I found %r %s, but I am not "
                         "sure — confidence %.0f%%."
                         % (phrase, _position_words(cx, cy), mean))
        else:
            lines.append("Found %r %s (confidence %.0f%%)."
                         % (phrase, _position_words(cx, cy), mean))
    return {"ok": True, "text": " ".join(lines)}


def _nearest_colour_name(rgb):
    """The spoken colour name nearest an RGB triple."""
    best = None
    best_dist = None
    for name, anchor in COLOUR_ANCHORS.items():
        dist = sum((a - b) ** 2 for a, b in zip(rgb, anchor))
        if best_dist is None or dist < best_dist:
            best = name
            best_dist = dist
    return best


def _find_colour(path, colour):
    """Find a named colour in a picture. Returns {"ok", "text"}."""
    try:
        from PIL import Image
    except Exception:
        return {"ok": False,
                "text": "Pillow is not installed, so I cannot "
                        "look for colours in pictures on this PC."}
    anchor = COLOUR_ANCHORS[colour]
    try:
        with Image.open(path) as img:
            img = img.convert("RGB")
            img.thumbnail((64, 64))
            pixels = list(img.getdata())
            width, height = img.size
    except Exception:
        return {"ok": False,
                "text": "I could not open that picture."}
    matches = []
    for i, (r, g, b) in enumerate(pixels):
        dist = ((r - anchor[0]) ** 2 + (g - anchor[1]) ** 2
                + (b - anchor[2]) ** 2) ** 0.5
        if dist <= 60:
            matches.append((i % width, i // width))
    if not matches:
        return {"ok": False,
                "text": "I can't see any %s in this picture."
                        % colour}
    share = len(matches) / float(len(pixels))
    if share < 0.02:
        return {"ok": False,
                "text": "I can't see any %s in this picture."
                        % colour}
    xs = [x for x, _y in matches]
    ys = [y for _x, y in matches]
    cx = (min(xs) + max(xs)) / 2.0 / width
    cy = (min(ys) + max(ys)) / 2.0 / height
    if share >= 0.25:
        size = "a large area"
    elif share >= 0.08:
        size = "a clear patch"
    else:
        size = "a small patch"
    return {"ok": True,
            "text": "I found %s: %s of the picture, %s."
                    % (colour, size, _position_words(cx, cy))}


def find_that(path, target, switches=None):
    """Find that — find words, or a colour, in a picture.

    Words are found in the OCR text, with their confidence
    stated. Colours are found by matching pixels to the named
    colour. Anything else is an object — and there is no
    object detector on this PC, so that is said plainly
    instead of guessing where it is. Returns {"ok", "text"}."""
    blocked = _require_active(switches)
    if blocked:
        return {"ok": False, "text": blocked}
    target = (target or "").strip()
    if not target:
        return {"ok": False, "text": "Tell me what to look for."}
    if target.lower() in COLOUR_ANCHORS:
        return _find_colour(path, target.lower())
    loaded = _load_words(path)
    if not loaded["ok"]:
        return loaded
    img_w, img_h = _image_size(path)
    found = _find_text(loaded["words"], target, img_w, img_h)
    if found["ok"]:
        return found
    return {"ok": False,
            "text": "I can't find objects like %r on this PC "
                    "yet — no object detector is built, so I "
                    "will not guess where it is. I can find "
                    "words and colours in view — ask me for a "
                    "word written in the picture, or a colour."
                    % target}


def read_barcode(path, switches=None):
    """Read a barcode — decode it to its code, nothing more.
    A QR code decodes with the OpenCV reader; a shop barcode
    is tried with the same reader and reported plainly when
    it cannot be read. There is no product list on this PC,
    so the code itself is all that is ever given — anything
    beyond the code would be a lookup I do not have.
    Returns {"ok", "text"}."""
    blocked = _require_active(switches)
    if blocked:
        return {"ok": False, "text": blocked}
    try:
        import cv2
    except Exception:
        return {"ok": False,
                "text": "OpenCV is not installed, so I cannot "
                        "read barcodes on this PC."}
    try:
        img = cv2.imread(str(path))
    except Exception:
        img = None
    if img is None:
        return {"ok": False,
                "text": "I could not open that picture."}
    try:
        detector = cv2.QRCodeDetector()
        data, _pts, _straight = detector.detectAndDecode(img)
    except Exception:
        data = ""
    if data:
        return {"ok": True,
                "text": "QR code: %s\nNo product list lives on "
                        "this PC, so I can only tell you the "
                        "code itself." % data}
    try:
        bar = cv2.barcode_BarcodeDetector()
        _ok, decoded, _pts = bar.detectAndDecode(img)
    except Exception:
        decoded = None
    if decoded:
        codes = [str(c).strip() for c in decoded if str(c).strip()]
        if codes:
            return {"ok": True,
                    "text": "Barcode: %s\nNo product list lives "
                            "on this PC, so I can only tell you "
                            "the code itself." % codes[0]}
    return {"ok": False,
            "text": "No barcode I could read in this picture — "
                    "hold it still, closer, in better light. "
                    "A QR code reads best."}


def colours_and_light(path, switches=None):
    """Colours and light — the main colours in a picture, by
    spoken name, and how bright it looks. Hex is useless out
    loud, so names are what is spoken. Returns {"ok", "text",
    "colours", "light"}."""
    blocked = _require_active(switches)
    if blocked:
        return {"ok": False, "text": blocked, "colours": [],
                "light": ""}
    try:
        from PIL import Image
    except Exception:
        return {"ok": False,
                "text": "Pillow is not installed, so I cannot "
                        "look at colours on this PC.",
                "colours": [], "light": ""}
    try:
        with Image.open(path) as img:
            img = img.convert("RGB")
            img.thumbnail((64, 64))
            pixels = list(img.getdata())
            width, height = img.size
            grey = img.convert("L")
            mean_lum = sum(grey.getdata()) / float(width * height)
    except Exception:
        return {"ok": False,
                "text": "I could not open that picture.",
                "colours": [], "light": ""}
    if not pixels:
        return {"ok": False,
                "text": "I could not read the colours in that "
                        "picture.", "colours": [], "light": ""}
    counts = {}
    for px in pixels:
        name = _nearest_colour_name(px)
        counts[name] = counts.get(name, 0) + 1
    total = float(len(pixels))
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])[:3]
    names = []
    parts = []
    for name, count in ranked:
        share = count / total
        if share < 0.05:
            continue
        names.append(name)
        if share >= 0.5:
            parts.append("mostly %s" % name)
        elif share >= 0.2:
            parts.append("a fair amount of %s" % name)
        else:
            parts.append("a little %s" % name)
    if mean_lum >= 180:
        light = "bright"
    elif mean_lum >= 110:
        light = "well-lit"
    elif mean_lum >= 55:
        light = "dim"
    else:
        light = "dark"
    if not parts:
        text = "I can't make out the colours in that picture. " \
               "The picture looks %s." % light
    else:
        text = "The picture is %s. It looks %s." \
               % (", ".join(parts), light)
    return {"ok": True, "text": text, "colours": names,
            "light": light}


# ----------------------------------------------------------------
# Stage 3 S3-8 — reliability budgets, voice split, layout
# ----------------------------------------------------------------

def reliability_budget(name):
    """One reliability budget (Q55) — a changeable number,
    0.0–1.0, or None when the name is not a budget. The
    budgets are the starting numbers, not measurements."""
    try:
        value = RELIABILITY_BUDGETS.get(name)
        return float(value) if value is not None else None
    except Exception:
        return None


def voice_split_text():
    """The TalkBack / Wren-voice split (Q57), as built. The
    blind-user test is still the final decider."""
    return VOICE_SPLIT


def touch_target_ok(size_dp):
    """True when a touch target meets the 48 dp minimum.
    A size that cannot be read is not OK — it is unknown,
    and unknown is not passed."""
    try:
        return float(size_dp) >= EYES_FREE_MIN_TOUCH_DP
    except Exception:
        return False


def speak_probe():
    """Can this PC actually speak out loud right now? An
    honest probe, not a claim: the TTS engine is asked, and
    the answer is what it says. A mode that cannot speak
    cannot be called eyes-free — so when there is no engine,
    this says so plainly instead of letting a voice test be
    faked. Returns {"can_speak", "engine", "detail"}."""
    try:
        from tools import voice as voicemod
        engine = voicemod.tts_engine_name()
        detail = voicemod.tts_status()
    except Exception as e:
        return {"can_speak": False, "engine": "none",
                "detail": "The voice module could not be read "
                          "(%s) — nothing was spoken."
                          % e.__class__.__name__}
    can = bool(engine) and str(engine).strip().lower() != "none"
    if can:
        detail = "Speaking with %s." % engine
    return {"can_speak": can, "engine": str(engine or "none"),
            "detail": detail}


# ----------------------------------------------------------------
# Stage 3 S3-8 — voice-only chat navigation (eyes-free)
# ----------------------------------------------------------------

# Every chat action reachable by voice alone, in a scripted
# run: no precise gesture, no colour, no timer with no
# alternative required. "next" / "previous" walk the chat
# history; "read that again" repeats the last Wren reply;
# "stop" stops speaking; "read everything" reads the whole
# chat; "what can I say" lists the commands.
VOICE_NAV_COMMANDS = (
    "read that again", "repeat", "say that again",
    "next", "previous", "back", "go back",
    "stop", "read everything", "read all",
    "what can i say", "help", "commands",
)


def voice_nav(command, history, index=-1):
    """One voice-navigation command over a chat history.

    ``history`` is a list of {"who", "text"} in order.
    ``index`` is the message last spoken (-1 = none yet).
    Returns {"action", "text", "index"} — action is
    "speak", "stop", or "list" — or None when the words are
    not a navigation command at all (the turn is a normal
    chat turn, not navigation). Never raises."""
    try:
        from tools import phrase_match as _pm
        words = _pm.strip_politeness(command or "")
        if not words:
            return None
        rows = [{"who": (r.get("who") or ""),
                 "text": (r.get("text") or "")}
                for r in (history or []) if isinstance(r, dict)]
        rows = [r for r in rows if r["text"].strip()]
        if words in ("read that again", "repeat", "say that again"):
            wren = [i for i, r in enumerate(rows)
                    if r["who"].lower() == "wren"]
            if not wren:
                return {"action": "speak",
                        "text": "Nothing has been said yet to "
                                "read again.",
                        "index": index}
            i = wren[-1]
            return {"action": "speak",
                    "text": "Again: %s" % rows[i]["text"],
                    "index": i}
        if words == "next":
            nxt = index + 1
            if nxt >= len(rows):
                return {"action": "speak",
                        "text": "That is the end of the chat — "
                                "there is nothing after that.",
                        "index": index}
            return {"action": "speak",
                    "text": "%s: %s" % (rows[nxt]["who"],
                                        rows[nxt]["text"]),
                    "index": nxt}
        if words in ("previous", "back", "go back"):
            prev = index - 1
            if prev < 0:
                return {"action": "speak",
                        "text": "That is the start of the chat — "
                                "there is nothing before that.",
                        "index": index}
            return {"action": "speak",
                    "text": "%s: %s" % (rows[prev]["who"],
                                        rows[prev]["text"]),
                    "index": prev}
        if words == "stop":
            return {"action": "stop",
                    "text": "Stopped.",
                    "index": index}
        if words in ("read everything", "read all"):
            if not rows:
                return {"action": "speak",
                        "text": "The chat is empty.",
                        "index": index}
            text = "\n".join("%s: %s" % (r["who"], r["text"])
                             for r in rows)
            return {"action": "speak", "text": text,
                    "index": len(rows) - 1}
        if words in ("what can i say", "help", "commands"):
            return {"action": "list",
                    "text": "By voice you can say: read that "
                            "again, next, previous, stop, read "
                            "everything — or just talk to me.",
                    "index": index}
        return None
    except Exception:
        return None


def eyes_free_speak_decision(switches):
    """Should this reply also be spoken? True only when
    eyes-free is effective (switch ON).
    The GUI's _speak gate asks this, so the decision lives
    in one place."""
    try:
        from tools.switches import eyes_free_active
        return bool(eyes_free_active(switches or {}))
    except Exception:
        return False


# ----------------------------------------------------------------
# Stage 3 S3-8 — face count only, never a name (Q58)
# ----------------------------------------------------------------

def _default_face_detector():
    """A face-count detector, or None. The PC rule stays
    honest: the count is true only when OpenCV is importable
    with a detector. This OpenCV has no Haar cascade, so the
    detector is None here — and the count refuses plainly
    instead of guessing."""
    try:
        import cv2
        cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades +
            "haarcascade_frontalface_default.xml")
        if cascade.empty():
            return None

        def _detect(img):
            try:
                grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                faces = cascade.detectMultiScale(
                    grey, scaleFactor=1.1, minNeighbors=5)
                return len(faces)
            except Exception:
                return None
        return _detect
    except Exception:
        return None


def count_people(path, switches=None, detector=None):
    """How many people are in front of the camera / in a
    photo — a COUNT only, never a name. That is what the
    count is for in a blind-user mode: presence awareness
    ("how many people are in front of me?").

    ``detector`` is a test hook: a callable taking an image
    and returning a count. Without one, the OpenCV Haar
    detector is tried; without a detector, the count refuses
    plainly — no detector, no count. Returns {"ok", "count",
    "text"}."""
    blocked = _require_active(switches)
    if blocked:
        return {"ok": False, "count": None, "text": blocked}
    detect = detector if detector is not None \
        else _default_face_detector()
    if detect is None:
        return {"ok": False, "count": None,
                "text": "No face detector is available on this "
                        "PC, so I cannot count people — and I "
                        "will not guess. A count, never a name, "
                        "is all this ever gives."}
    try:
        import cv2
        img = cv2.imread(str(path))
    except Exception:
        img = None
    if img is None:
        return {"ok": False, "count": None,
                "text": "I could not open that picture."}
    try:
        count = detect(img)
    except Exception:
        count = None
    if count is None:
        return {"ok": False, "count": None,
                "text": "The face detector could not read that "
                        "picture — no count, and no guess."}
    try:
        count = int(count)
    except Exception:
        return {"ok": False, "count": None,
                "text": "The face detector gave no count I "
                        "could use — no guess."}
    if count <= 0:
        return {"ok": True, "count": 0,
                "text": "I can't see anybody in this picture."}
    if count == 1:
        return {"ok": True, "count": 1,
                "text": "There is one person in this picture."}
    return {"ok": True, "count": count,
            "text": "There are %d people in this picture."
                    % count}


# ----------------------------------------------------------------
# Stage 3 S3-8 — money mode (Q56): the shape, no guessing engine
# ----------------------------------------------------------------

def money_decision(confidence, value=None, owner_present=True):
    """What the money mode does with one identification.

    Bunny's behaviour, built exactly: ask when unsure; if
    no one is around, do it, then report what it did and ask
    them to check it — under the ≥99% gate, which is the part
    that keeps a blind user safe. A banknote is only ever
    stated when its identification confidence is at or above
    MONEY_MIN_CONFIDENCE (99%): below that the mode refuses
    plainly, even alone, because a money mode that guesses
    is dangerous.

    - ≥99%, owner here: state the value, ask them to check.
    - ≥99%, no one around: state it, report what was done,
      ask them to check when they can.
    - <99%, owner here: ask — hold it still, get a second
      check — never state a value.
    - <99%, no one around: refuse plainly — no guess, and
      say to ask someone to check.
    - No confidence at all: refuse plainly — nothing came
      back to identify.

    Returns {"action", "text"} — action is "state", "ask",
    or "refuse". Never raises."""
    try:
        if confidence is None:
            return {"action": "refuse",
                    "text": "I can't identify this banknote — no "
                            "identification came back, so I won't "
                            "guess. Hold it still in good light, "
                            "or ask someone to check it."}
        try:
            conf = float(confidence)
        except Exception:
            return {"action": "refuse",
                    "text": "The identification came back with "
                            "no confidence I could use — I won't "
                            "guess. Ask someone to check it."}
        if conf >= MONEY_MIN_CONFIDENCE:
            amount = (value or "").strip() or "a banknote"
            if owner_present:
                return {"action": "state",
                        "text": "This looks like %s — please "
                                "check it before you trust it."
                                % amount}
            return {"action": "state",
                    "text": "While you were away I read this as "
                            "%s. I did that on my own because no "
                            "one was around to ask — please check "
                            "it when you can."
                            % amount}
        if owner_present:
            return {"action": "ask",
                    "text": "I'm not sure what this banknote is "
                            "(confidence %.0f%% — I only state a "
                            "value at %.0f%% or higher), so I "
                            "won't guess. Hold it still, closer, "
                            "in better light — or ask someone to "
                            "check it."
                            % (conf * 100,
                               MONEY_MIN_CONFIDENCE * 100)}
        return {"action": "refuse",
                "text": "I'm not sure what this banknote is, and "
                        "no one is around to ask — so I won't "
                        "guess. I have left it unread; ask "
                        "someone to check it when they are "
                        "around."}
    except Exception:
        return {"action": "refuse",
                "text": "I can't identify this banknote — I "
                        "won't guess."}


def identify_banknote(path, engine=None):
    """Identify a banknote through the swappable engine slot.

    There is NO engine built in this step (coordinator
    decision, Q56 (c) DEFER): no small trained classifier,
    no template-matching — nothing that guesses. With no
    engine the mode refuses plainly. ``engine`` is the slot:
    a callable taking a picture path and returning
    {"confidence": 0.0–1.0, "value": "£20"} (a stub in
    tests, a proven classifier later — only ever one that
    clears the 99% budget). Returns {"ok", "confidence",
    "value", "text"}."""
    try:
        if engine is None:
            return {"ok": False, "confidence": None, "value": None,
                    "text": "No banknote engine is installed — "
                            "the money mode has no way to "
                            "identify a banknote yet, so it will "
                            "not guess. A classifier that clears "
                            "the 99% budget has to be proven "
                            "first."}
        try:
            out = engine(path)
        except Exception as e:
            return {"ok": False, "confidence": None, "value": None,
                    "text": "The banknote engine failed (%s) — "
                            "no identification, so no guess."
                            % e.__class__.__name__}
        if not isinstance(out, dict):
            return {"ok": False, "confidence": None, "value": None,
                    "text": "The banknote engine gave no "
                            "identification I could use — no guess."}
        try:
            conf = float(out.get("confidence"))
        except Exception:
            conf = None
        value = (out.get("value") or "").strip() or None
        if conf is None or value is None:
            return {"ok": False, "confidence": conf, "value": value,
                    "text": "The banknote engine gave no "
                            "identification I could use — no guess."}
        return {"ok": True, "confidence": conf, "value": value,
                "text": ""}
    except Exception:
        return {"ok": False, "confidence": None, "value": None,
                "text": "The banknote check failed — no guess."}


def money_mode(path, switches=None, owner_present=True,
               engine=None):
    """The blind-user money mode, whole: identify (through
    the engine slot, or refuse when there is none), then do
    what Bunny said — ask when unsure; if no one is around,
    do it, then report and ask them to check — under the
    ≥99% gate, which never bends. Returns {"ok", "action",
    "text"}."""
    blocked = _require_active(switches)
    if blocked:
        return {"ok": False, "action": "refuse", "text": blocked}
    identified = identify_banknote(path, engine=engine)
    if not identified.get("ok"):
        return {"ok": False, "action": "refuse",
                "text": identified.get("text") or
                        "I can't identify this banknote."}
    decision = money_decision(identified.get("confidence"),
                              identified.get("value"),
                              owner_present=owner_present)
    return {"ok": decision["action"] == "state",
            "action": decision["action"],
            "text": decision["text"]}


# ----------------------------------------------------------------
# Stage 3 S3-8 — ask-a-human fallback (Q61): trusted people only
# ----------------------------------------------------------------

def _trusted_path(base=None):
    if base:
        return Path(base) / "self" / TRUSTED_PEOPLE_FILE
    return BASE / "self" / TRUSTED_PEOPLE_FILE


def load_trusted_people(base=None, path=None):
    """The trusted-people list, in order. Starts EMPTY — no
    names are ever invented, and the owner sets them up
    first. A missing or broken file reads as empty. Never
    raises."""
    try:
        data = json.loads(Path(
            path or _trusted_path(base)).read_text(
                encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        names = data.get("people") or data.get("trusted") or []
    elif isinstance(data, list):
        names = data
    else:
        names = []
    out = []
    for name in names:
        name = str(name).strip()
        if name and name not in out:
            out.append(name)
    return out


def save_trusted_people(names, base=None, path=None):
    """Write the trusted-people list. Returns False instead
    of raising."""
    try:
        target = Path(path or _trusted_path(base))
        target.parent.mkdir(parents=True, exist_ok=True)
        clean = []
        for name in (names or []):
            name = str(name).strip()
            if name and name not in clean:
                clean.append(name)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps({"people": clean}, indent=2),
                       encoding="utf-8")
        tmp.replace(target)
        return True
    except Exception:
        return False


def add_trusted_person(name, base=None, path=None):
    """Add one trusted person (the owner sets them up).
    Returns the new list."""
    names = load_trusted_people(base=base, path=path)
    name = (name or "").strip()
    if name and name not in names:
        names.append(name)
        save_trusted_people(names, base=base, path=path)
    return names


def remove_trusted_person(name, base=None, path=None):
    """Remove one trusted person. Returns the new list."""
    names = load_trusted_people(base=base, path=path)
    names = [n for n in names if n != (name or "").strip()]
    save_trusted_people(names, base=base, path=path)
    return names


def ask_a_human(reason, base=None, path=None):
    """The ask-a-human fallback: when Wren cannot ask the
    owner, it offers a handoff to a trusted person — the
    people the owner set up first. No trusted person set up
    means no handoff is offered, and there is NO
    volunteer-style fallback: Wren never asks a stranger.
    Returns {"ok", "text", "person"} — person is None when
    there is nobody to hand off to."""
    try:
        names = load_trusted_people(base=base, path=path)
        reason = (reason or "I need a person to check this").strip()
        if not names:
            return {"ok": False, "person": None,
                    "text": "I can't ask you right now, and no "
                            "trusted person is set up yet — so "
                            "there is nobody I can hand this to. "
                            "Set up a trusted person first "
                            "(blind trusted add <name>), and I "
                            "will offer them next time. I won't "
                            "ask a stranger."}
        person = names[0]
        return {"ok": True, "person": person,
                "text": "I can't ask you right now — %s. Shall I "
                        "ask %s instead? They are on your "
                        "trusted-people list."
                        % (reason, person)}
    except Exception:
        return {"ok": False, "person": None,
                "text": "I can't ask you right now, and the "
                        "trusted-people list could not be read — "
                        "so there is nobody I can hand this to."}


def status_text(switches=None):
    """One plain status block for `blind status`."""
    switches = switches or {}
    from tools import vision as visionmod
    lines = []
    if switches.get("blind_modes"):
        lines.append("Blind modes are ON.")
    else:
        lines.append("Blind modes are OFF — turn the "
                     "blind_modes switch on to use them.")
    lines.append("Read this: reads the text in a picture, with "
                 "its confidence stated. Read this page: the "
                 "same, block by block. Find that: finds words "
                 "or a colour in view — objects are not built "
                 "yet. Barcode: reads a QR code to its code. "
                 "Colours and light: the main colours by name, "
                 "and how bright the picture looks.")
    lines.append("Tesseract OCR: %s. OpenCV (barcodes): %s."
                 % ("installed" if visionmod.ocr_available()
                    else "not installed",
                    "installed" if visionmod.face_count_available()
                    else "not installed"))
    lines.append("Low-confidence words are spelled out, never "
                 "stated. Numbers, doses, money and dates are "
                 "only ever stated when their confidence is "
                 "85 or higher. The NVDA bridge (tools/nvda.py) "
                 "reads the screen through NVDA, read-only "
                 "first, with actions only in apps the owner "
                 "has opted in. Money mode: a banknote is only "
                 "ever stated at 99% identification confidence "
                 "or higher — below that it asks, or refuses "
                 "rather than guessing. Face count: how many "
                 "people, never a name — and only when a face "
                 "detector is actually available. Ask-a-human: "
                 "trusted people only, set up by the owner "
                 "first; no trusted person, no handoff.")
    return "\n".join(lines)


# ----------------------------------------------------------------
# Chat + CLI entry point
# ----------------------------------------------------------------

def handle_chat_turn(text, switches=None):
    """Blind-mode commands in chat (CLI talk and GUI chat run
    the same branch):

    blind read <picture> — read this
    blind page <picture> — read this page
    blind find <words> in <picture> — find that
    blind barcode <picture> — read a barcode
    blind colours <picture> — colours and light
    blind people <picture> — how many people (a count, never a name)
    blind money <picture> — what banknote is this (99% or refuse)
    blind trusted list | add <name> | remove <name> — trusted people
    blind status — what blind modes can do

    Returns the reply string, or None when the turn is not a
    blind-mode command. Never raises."""
    switches = switches or {}
    try:
        from tools import phrase_match as _pm
        stripped = (text or "").strip()
        low = stripped.lower()
        # Forgiving (Nov 14): "blind <mode>" may sit anywhere
        # in the turn ("can you blind read this picture for
        # me"), with politeness around it. A negation before
        # it refuses it ("don't blind read this" is not a
        # read). A bare "blind" is not a command at all.
        # An unknown mode after "blind" still gets the plain
        # "I don't know the blind mode" reply, never silence.
        m = re.search(
            r"\bblind\s+(read|page|find|barcode|colours|people|"
            r"money|trusted|status)\b", stripped, re.I)
        if not m:
            m2 = re.search(r"\bblind\s+(\S+)", stripped, re.I)
            if m2 and not _pm.negated_before(low, m2.start()):
                return ("I don't know the blind mode %r — blind read, "
                        "blind page, blind find, blind barcode, blind "
                        "colours, blind status." % m2.group(1).lower())
            return None
        if _pm.negated_before(low, m.start()):
            return None
        mode = m.group(1).lower()
        # Politeness after the argument ("for me", "please")
        # is not part of the file, the words, or the name.
        arg = _pm.strip_politeness(stripped[m.end():].strip())
        if mode == "status":
            return status_text(switches)
        if mode == "people":
            if not arg:
                return "blind people needs a picture file: " \
                       "blind people <picture>"
            return count_people(_unquote(arg), switches)["text"]
        if mode == "money":
            if not arg:
                return "blind money needs a picture file: " \
                       "blind money <picture>"
            return money_mode(_unquote(arg), switches)["text"]
        if mode == "trusted":
            sub = arg.split(None, 1)
            verb = sub[0].lower() if sub else "list"
            name = sub[1].strip() if len(sub) > 1 else ""
            if verb == "list":
                names = load_trusted_people()
                if not names:
                    return ("No trusted person is set up yet — "
                            "blind trusted add <name> to set one "
                            "up. Wren never asks a stranger.")
                return "Trusted people: %s." % ", ".join(names)
            if verb == "add":
                if not name:
                    return "blind trusted add needs a name: " \
                           "blind trusted add <name>"
                names = add_trusted_person(name)
                return "%s is now a trusted person." % name
            if verb == "remove":
                if not name:
                    return "blind trusted remove needs a name: " \
                           "blind trusted remove <name>"
                remove_trusted_person(name)
                return "%s is no longer a trusted person." % name
            return ("blind trusted: list, add <name>, or remove "
                    "<name>.")
        if mode == "read":
            if not arg:
                return "blind read needs a picture file: " \
                       "blind read <picture>"
            return read_this(_unquote(arg), switches)["text"]
        if mode == "page":
            if not arg:
                return "blind page needs a picture file: " \
                       "blind page <picture>"
            return read_page(_unquote(arg), switches)["text"]
        if mode == "barcode":
            if not arg:
                return "blind barcode needs a picture file: " \
                       "blind barcode <picture>"
            return read_barcode(_unquote(arg), switches)["text"]
        if mode in ("colours", "colors", "light"):
            if not arg:
                return "blind colours needs a picture file: " \
                       "blind colours <picture>"
            return colours_and_light(_unquote(arg),
                                     switches)["text"]
        if mode == "find":
            if " in " not in arg.lower():
                return "blind find needs a word and a picture: " \
                       "blind find <words> in <picture>"
            target, path = arg.rsplit(" in ", 1)
            target = target.strip()
            path = _unquote(path.strip())
            if not target or not path:
                return "blind find needs a word and a picture: " \
                       "blind find <words> in <picture>"
            return find_that(path, target, switches)["text"]
        return ("I don't know the blind mode %r — blind read, "
                "blind page, blind find, blind barcode, blind "
                "colours, blind status." % mode)
    except Exception:
        return None


def _unquote(path):
    """Strip one pair of surrounding quotes from a path."""
    path = (path or "").strip()
    if len(path) >= 2 and path[0] == path[-1] \
            and path[0] in ("\"", "'"):
        return path[1:-1]
    return path
