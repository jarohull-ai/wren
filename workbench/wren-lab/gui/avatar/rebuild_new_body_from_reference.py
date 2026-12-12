"""Rebuild the NEW Wren avatar pieces from Bunny's chosen reference
image (the full-body rendered art, workspace/user/files/26841_1_x8sf.jpg).

This is a TOTAL REBUILD (Bunny, 2026-11-21 ~03:59): the PIL-drawn
New avatar still looked wrong to her, so the pieces are cut from
her reference art instead of drawn with code. The puppet geometry
is re-derived from the reference (it has different proportions
from the old puppet: smaller head, shorter torso, longer legs),
so wren_avatar.py SPECS + joints + pose targets are updated to
match (see the rebuild notes in that file).

Pipeline:
  1. Load the cleaned reference (ref_body_clean.png, 291x977,
     black background removed, 'Idle...' text dropped).
  2. Place it on a 1120x2240 transparent puppet canvas with the
     transform: puppet_x = (crop_x - 142)*2 + 560,
     puppet_y = crop_y*2 + 36  (scale 2.0, head top at y=40,
     feet at y~1986).
  3. Cut the 11 pieces at the NEW SPECS rects, each masked to
     its own anatomical region (so no body part appears in two
     pieces and leaves a ghost when another piece moves).
  4. Mouth: lips are cut from the face by colour (lips are
     pinker/more saturated than the pale skin); the lip region
     in the head piece is filled with sampled cheek skin so the
     head has no mouth of its own.
  5. Thumbs-up hand: byte-copy of the old piece (the reference
     has no thumbs-up pose).

Run:  python3 -m gui.avatar.rebuild_new_body_from_reference
Writes gui/avatar/pieces_new/ (same 11 filenames).
"""
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw

BASE = Path(__file__).resolve().parent
OLD_PIECES = BASE / "pieces"
NEW_PIECES = BASE / "pieces_new"
REF = BASE / "ref_body_clean.png"

# Puppet canvas.
CANVAS_W, CANVAS_H = 1120, 2240
# Transform: crop -> puppet. Crop centre x 142 -> puppet 560,
# scale 2.0, head top (crop y 2) -> puppet y 40.
SCALE = 2.0
CX = 142.0
OY = 36.0


def to_puppet(cx, cy):
    return ((cx - CX) * SCALE + 560.0, cy * SCALE + OY)


# --- New geometry (puppet coords), measured from the reference ---
NECK = (560.0, 374.0)
SHOULDER_L = (386.0, 456.0)
SHOULDER_R = (736.0, 456.0)
ELBOW_L = (356.0, 726.0)
ELBOW_R = (756.0, 726.0)
WRIST_L = (316.0, 996.0)
WRIST_R = (806.0, 996.0)
WAIST = (560.0, 650.0)
FEET = (560.0, 1986.0)
MOUTH_C = (550.0, 296.0)

# NEW SPECS: (x, y, w, h, pivot_x, pivot_y) in puppet coords.
SPECS = {
    "head": (360, 20, 410, 480, 560, 374),
    "torso": (311, 400, 500, 850, 560, 650),
    "legs": (280, 1100, 560, 940, 560, 1986),
    "armUpperL": (280, 400, 220, 400, 386, 456),
    "armForeL": (270, 680, 170, 360, 356, 726),
    "handL": (265, 980, 85, 210, 316, 996),
    "armUpperR": (620, 400, 220, 400, 736, 456),
    "armForeR": (680, 680, 170, 360, 756, 726),
    "handR": (770, 980, 85, 210, 806, 996),
    "mouth": (510, 282, 80, 28, 550, 282),
    "handRThumbup": (710, 980, 150, 166, 806, 996),
}

# Filenames, matching wren_avatar.PIECE_FILES.
PIECE_FILES = {
    "legs": "wren_legs.png",
    "torso": "wren_torso.png",
    "armUpperL": "wren_arm_upper_l.png",
    "armForeL": "wren_arm_fore_l.png",
    "handL": "wren_hand_l.png",
    "armUpperR": "wren_arm_upper_r.png",
    "armForeR": "wren_arm_fore_r.png",
    "handR": "wren_hand_r.png",
    "handRThumbup": "wren_hand_r_thumbup.png",
    "head": "wren_head.png",
    "mouth": "wren_mouth.png",
}

# Torso/legs boundary: the torso owns down to y=1205, the legs
# own from y=1195 down — a 10px overlap so the seam never shows
# as a hairline gap. (The old puppet met at y=1450.)
TORSO_BOTTOM = 1205
LEGS_TOP = 1195


def _capsule_mask(draw, p1, p2, width):
    """A thick line with round ends, on a mask ImageDraw."""
    r = width / 2.0
    draw.line([p1, p2], fill=255, width=int(width))
    for p in (p1, p2):
        draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=255)


def _place_reference():
    """Paste the cleaned reference onto the puppet canvas."""
    ref = Image.open(REF).convert("RGBA")
    w, h = ref.size
    big = ref.resize((int(w * SCALE), int(h * SCALE)), Image.LANCZOS)
    # Crop origin (0,0) maps to puppet ((0-142)*2+560, 0*2+36) = (276, 36).
    ox = int((0 - CX) * SCALE + 560.0)
    oy = int(OY)
    canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    canvas.alpha_composite(big, (ox, oy))
    return canvas


def _mask_for(name, canvas):
    """Anatomical mask (L image, 255 = this piece owns the pixel)
    for piece ``name``, on the full puppet canvas."""
    m = Image.new("L", (CANVAS_W, CANVAS_H), 0)
    d = ImageDraw.Draw(m)
    if name == "head":
        # Hair + face ellipse (down to the jaw), plus a WIDE
        # jaw/neck/collar rect — the jaw is wider than the neck,
        # and a narrow neck rect pinches the face below the chin.
        d.ellipse([405, 30, 715, 380], fill=255)
        d.rectangle([470, 320, 650, 470], fill=255)
    elif name == "torso":
        x, y, w, h, _, _ = SPECS["torso"]
        d.rectangle([x, y, x + w, y + h], fill=255)
        # Erase the arms (upper arm + forearm + hand capsules).
        for (s, e, wr) in ((SHOULDER_L, ELBOW_L, WRIST_L),
                           (SHOULDER_R, ELBOW_R, WRIST_R)):
            _capsule_mask(d, s, e, 78)
            _capsule_mask(d, e, wr, 66)
            _capsule_mask(d, wr, (wr[0], wr[1] + 150), 60)
        # Erase the head/neck (it belongs to the head piece).
        d.ellipse([405, 30, 715, 380], fill=0)
        d.rectangle([470, 320, 650, 470], fill=0)
        # Erase below the torso/legs boundary.
        d.rectangle([0, TORSO_BOTTOM, CANVAS_W, CANVAS_H], fill=0)
    elif name == "legs":
        x, y, w, h, _, _ = SPECS["legs"]
        d.rectangle([x, y, x + w, y + h], fill=255)
        # Legs own from the boundary down; the torso owns above it
        # (10px overlap with the torso's bottom, so no seam).
        d.rectangle([0, 0, CANVAS_W, LEGS_TOP], fill=0)
        # Erase the hands (they belong to the hand pieces).
        for wr in (WRIST_L, WRIST_R):
            _capsule_mask(d, wr, (wr[0], wr[1] + 150), 60)
    elif name in ("armUpperL", "armUpperR"):
        s = SHOULDER_L if name == "armUpperL" else SHOULDER_R
        e = ELBOW_L if name == "armUpperL" else ELBOW_R
        # Shoulder cap + upper-arm capsule.
        d.ellipse([s[0] - 55, s[1] - 55, s[0] + 55, s[1] + 55], fill=255)
        _capsule_mask(d, s, e, 78)
    elif name in ("armForeL", "armForeR"):
        e = ELBOW_L if name == "armForeL" else ELBOW_R
        wr = WRIST_L if name == "armForeL" else WRIST_R
        d.ellipse([e[0] - 40, e[1] - 40, e[0] + 40, e[1] + 40], fill=255)
        _capsule_mask(d, e, wr, 66)
    elif name in ("handL", "handR"):
        wr = WRIST_L if name == "handL" else WRIST_R
        _capsule_mask(d, wr, (wr[0], wr[1] + 150), 60)
        d.ellipse([wr[0] - 30, wr[1] - 30, wr[0] + 30, wr[1] + 30],
                  fill=255)
    elif name == "mouth":
        x, y, w, h, _, _ = SPECS["mouth"]
        d.rectangle([x, y, x + w, y + h], fill=255)
    return m


def _cut_piece(canvas, name):
    """Cut piece ``name`` from the canvas at its SPECS rect,
    masked to its anatomical region. Returns the piece image."""
    x, y, w, h, _, _ = SPECS[name]
    mask = _mask_for(name, canvas)
    # Apply the mask to the canvas alpha.
    rgba = canvas.copy()
    alpha = rgba.split()[3]
    # new alpha = old alpha AND mask
    import numpy as np
    a = np.asarray(alpha).astype(np.uint16)
    mm = np.asarray(mask).astype(np.uint16)
    new_a = ((a * mm) // 255).astype(np.uint8)
    rgba.putalpha(Image.fromarray(new_a, "L"))
    return rgba.crop((x, y, x + w, y + h))


def main():
    canvas = _place_reference()
    NEW_PIECES.mkdir(parents=True, exist_ok=True)
    # Cut the body pieces (not the mouth yet — the head needs
    # its lips filled first, and the mouth is cut by colour).
    for name in ("head", "torso", "legs", "armUpperL", "armForeL",
                 "handL", "armUpperR", "armForeR", "handR"):
        piece = _cut_piece(canvas, name)
        out_path = NEW_PIECES / PIECE_FILES[name]
        piece.save(out_path)
        print("wrote %s (%dx%d)" % (out_path, piece.width, piece.height))
    # Mouth: a straight crop of the lip region (lips + surrounding
    # skin, 80x28, fully opaque). At rest it aligns pixel-perfect
    # with the same lips in the head piece (invisible); when Wren
    # speaks it stretches vertically, which reads as the mouth
    # opening. (Colour-thresholding the lips does NOT work here:
    # the reference lips are a muted mauve, barely redder than
    # the pale skin, so a red threshold finds 0 pixels.)
    x, y, w, h, _, _ = SPECS["mouth"]
    region = canvas.crop((x, y, x + w, y + h)).convert("RGBA")
    region.save(NEW_PIECES / "wren_mouth.png")
    print("wrote %s (lip-region crop, opaque)" % (NEW_PIECES / "wren_mouth.png"))
    # The head keeps its own lips (no skin fill) — the mouth piece
    # is the same pixels, so at rest there is no double mouth.
    # Thumbs-up hand: byte-copy of the old piece (the reference
    # has no thumbs-up pose).
    shutil.copyfile(OLD_PIECES / "wren_hand_r_thumbup.png",
                    NEW_PIECES / "wren_hand_r_thumbup.png")
    print("copied %s" % (NEW_PIECES / "wren_hand_r_thumbup.png"))


if __name__ == "__main__":
    main()
