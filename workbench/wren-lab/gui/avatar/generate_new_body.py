"""Generate the NEW Wren body pieces (V37 avatar port, fixed Nov 21).

Draws the new avatar — emo undercut, chin-length PURE cyber tube
locks, pale white panel/vent body, boy-shaped chest, no coat, no
tubes on the arms/legs — in Wren PC's own pieced-PNG system
(``gui/avatar/wren_avatar.py`` SPECS rects/pivots, 1120x2240
puppet). PIL only, no network, no model. Re-runnable::

    python3 -m gui.avatar.generate_new_body

Writes ``gui/avatar/pieces_new/`` (same filenames as PIECE_FILES).
Hands, thumbs-up hand and mouth are byte-copies of the old pieces
(they already match the new pale body); the head reuses the old
face (masked to the face oval) with new hair + cyber lines; the
torso, legs and arms are full redraws. Every piece has a
TRANSPARENT background — no background rectangle is baked into
the art (background-blend requirement, V37 plan section 7).

The hair is the fix (Nov 21): the locks flow from the crown DOWN
THE SIDES to chin length, following the face oval — they are NOT
a vertical grid across the top. A vertical grid reads as a cage;
side-flowing locks read as hair. The viewer's right is the
undercut (shorter locks, scalp showing with circuit lines); the
viewer's left is the long side. The fringe sweeps diagonally
across the forehead from the part, ending at brow level.

Measured landmarks this generator defines (puppet coords — the
pose targets in wren_avatar.py are derived from these, see the
V37 plan sections 5b/5c):
- pec plates: right (viewer's left) x 372-532, left (viewer's
  right, Wren's left) x 588-748, y 695-875; left pec centre
  (668, 785) = the heart. Heart wrist (620, 850): palm centre
  (599, 794) sits on the inner left pec, fingertips (576, 728)
  reach its upper edge — the same hand placement as the
  confirmed Signal heart, elbow (931, 903).
- chest at folded height (puppet y 860): x 390-730. Folded
  wrists (601, 860)/(519, 860) sit ~129 px inside the chest
  side edges, so the fingertips reach the chest edges.
- waist at puppet y 1150: x 445-675 (half-width 115). Hips
  wrists (390, 1150)/(730, 1150) sit just outside the waist.
"""
import math
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

BASE = Path(__file__).resolve().parent
OLD_PIECES = BASE / "pieces"
NEW_PIECES = BASE / "pieces_new"

# Palette (plan section 3): pale white body, same as the face.
BODY = (232, 233, 234, 255)
HI = (244, 245, 246, 255)
SHADE = (200, 204, 207, 255)
SEAM = (154, 160, 163, 255)
SEAM_DARK = (120, 126, 130, 255)
DARK = (42, 45, 49, 255)
JOINT = (28, 30, 34, 255)
TEAL = (55, 224, 200, 255)
TEAL_DIM = (32, 160, 145, 255)
TUBE = (221, 224, 226, 255)
TUBE_DARK = (150, 156, 160, 255)
# Hair under-layer: darker than the locks, so the locks stand out.
HAIR_UNDER = (186, 190, 194, 255)
# Metallic tube highlight (near-white) and shadow.
TUBE_HI = (247, 248, 249, 255)
TUBE_SHADOW = (128, 134, 138, 255)

# Torso silhouette: half-width of the body (piece coords, centre
# x=250) at each piece y. Waist (piece y 550 = puppet y 1150) is
# 115 px — the hips pose is solved against it.
TORSO_HALF_WIDTH = (
    (0, 150), (60, 172), (120, 185), (200, 180), (300, 160),
    (400, 140), (480, 125), (550, 115), (620, 118), (700, 126),
    (780, 130), (850, 126),
)
# Pec plates (piece coords): right (viewer's left), left (viewer's
# right — Wren's left, the heart side).
PEC_R = (61, 95, 221, 275)
PEC_L = (277, 95, 437, 275)


def _half_width(y):
    pts = TORSO_HALF_WIDTH
    if y <= pts[0][0]:
        return pts[0][1]
    for (y0, w0), (y1, w1) in zip(pts, pts[1:]):
        if y <= y1:
            t = (y - y0) / (y1 - y0)
            return w0 + t * (w1 - w0)
    return pts[-1][1]


def _capsule(draw, p1, p2, width, fill, outline=None, outline_w=2):
    """A thick line with round ends (a tube / limb segment)."""
    r = width / 2.0
    draw.line([p1, p2], fill=fill, width=int(width))
    for p in (p1, p2):
        draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=fill)
    if outline is not None:
        draw.line([p1, p2], fill=outline, width=int(width) + 2 * outline_w)
        # redraw the fill on top so the outline is only a rim
        draw.line([p1, p2], fill=fill, width=int(width))
        for p in (p1, p2):
            draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r],
                         fill=fill, outline=outline, width=outline_w)


def _tube_lock(draw, p1, p2, width=24):
    """One straight cyber tube lock: pale capsule with a metallic
    highlight stripe, dark segment rings and a small teal accent
    at every other joint."""
    _capsule(draw, p1, p2, width, TUBE, outline=TUBE_DARK)
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length < 10:
        return
    ux, uy = dx / length, dy / length
    # perpendicular unit vector, for the highlight / rings
    px, py = -uy, ux
    half = width / 2.0 - 1
    # Metallic highlight: a thin near-white stripe along the
    # upper-left side of the tube, so it reads as round metal
    # instead of a flat bar.
    hx, hy = -px * (width / 4.0), -py * (width / 4.0)
    draw.line([(p1[0] + hx, p1[1] + hy), (p2[0] + hx, p2[1] + hy)],
              fill=TUBE_HI, width=4)
    # Shadow stripe on the lower-right side.
    sx, sy = px * (width / 3.0), py * (width / 3.0)
    draw.line([(p1[0] + sx, p1[1] + sy), (p2[0] + sx, p2[1] + sy)],
              fill=TUBE_SHADOW, width=3)
    n = int(length // 55)
    for i in range(1, n + 1):
        t = i * 55.0
        cx, cy = p1[0] + ux * t, p1[1] + uy * t
        draw.line([(cx - px * half, cy - py * half),
                   (cx + px * half, cy + py * half)],
                  fill=TUBE_DARK, width=3)
        if i % 2 == 0:
            draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=TEAL_DIM)


def _curved_tube(draw, points, width=24):
    """A cyber tube lock following a curve: a chain of capsule
    segments through ``points``, with segment rings and a metallic
    highlight along the path. The locks flow from the crown down
    the sides — never a vertical grid."""
    if len(points) < 2:
        return
    # Tube body + outline, segment by segment (round joints at
    # each point make the curve smooth).
    for p1, p2 in zip(points, points[1:]):
        _capsule(draw, p1, p2, width, TUBE, outline=TUBE_DARK)
    # Highlight along the whole path, offset to the upper-left.
    hi_pts = [(x - width / 4.0, y - width / 4.0) for x, y in points]
    draw.line(hi_pts, fill=TUBE_HI, width=4, joint="curve")
    # Shadow along the lower-right side.
    sh_pts = [(x + width / 3.0, y + width / 3.0) for x, y in points]
    draw.line(sh_pts, fill=TUBE_SHADOW, width=3, joint="curve")
    # Segment rings every ~55 px along the path.
    total = 0.0
    seg_lens = []
    for p1, p2 in zip(points, points[1:]):
        seg_lens.append(math.hypot(p2[0] - p1[0], p2[1] - p1[1]))
        total += seg_lens[-1]
    n = int(total // 55)
    for i in range(1, n + 1):
        target = i * 55.0
        acc = 0.0
        for (p1, p2), sl in zip(zip(points, points[1:]), seg_lens):
            if acc + sl >= target:
                t = (target - acc) / sl if sl else 0.0
                cx = p1[0] + (p2[0] - p1[0]) * t
                cy = p1[1] + (p2[1] - p1[1]) * t
                dx, dy = p2[0] - p1[0], p2[1] - p1[1]
                ln = math.hypot(dx, dy) or 1.0
                px, py = -dy / ln, dx / ln
                half = width / 2.0 - 1
                draw.line([(cx - px * half, cy - py * half),
                           (cx + px * half, cy + py * half)],
                          fill=TUBE_DARK, width=3)
                if i % 2 == 0:
                    draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3],
                                 fill=TEAL_DIM)
                break
            acc += sl


def _vent_grid(draw, x0, y0, cols=3, rows=2, slot_w=16, slot_h=6, gap=8):
    """A small dark vent grille (slots)."""
    for r in range(rows):
        for c in range(cols):
            x = x0 + c * (slot_w + gap)
            y = y0 + r * (slot_h + gap)
            draw.rectangle([x, y, x + slot_w, y + slot_h], fill=DARK)


def _rivet(draw, x, y, r=4):
    draw.ellipse([x - r, y - r, x + r, y + r], fill=SEAM_DARK)
    draw.ellipse([x - r + 1, y - r + 1, x + r - 2, y + r - 2], fill=HI)


def _pec_plate(draw, box):
    """One boy-shaped pec plate: flat, broad, panel seams, rivets,
    vent grid. No signal waves."""
    x0, y0, x1, y1 = box
    draw.rounded_rectangle(box, radius=28, fill=HI, outline=SEAM_DARK,
                           width=3)
    # panel seam inset + rivets at the corners
    draw.rounded_rectangle([x0 + 10, y0 + 10, x1 - 10, y1 - 10], radius=20,
                           outline=SEAM, width=2)
    for rx, ry in ((x0 + 18, y0 + 18), (x1 - 18, y0 + 18),
                   (x0 + 18, y1 - 18), (x1 - 18, y1 - 18)):
        _rivet(draw, rx, ry)
    # vent grid, lower-outer corner
    _vent_grid(draw, x0 + 18, y1 - 62)
    # small teal accent dot, upper-inner corner
    draw.ellipse([x1 - 30, y0 + 20, x1 - 22, y0 + 28], fill=TEAL_DIM)


def _circuit_trace(draw, points, width=2):
    """A glowing circuit trace: a right-angle polyline with a dot
    at each corner, drawn in teal."""
    draw.line(points, fill=TEAL, width=width, joint="curve")
    for x, y in points:
        draw.ellipse([x - 3, y - 3, x + 3, y + 3], fill=TEAL)


# ----------------------------------------------------------------------
# Head — old face, new hair
# ----------------------------------------------------------------------

def make_head():
    W, H = 410, 630
    old = Image.open(OLD_PIECES / "wren_head.png").convert("RGBA")
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Neck + collar first (below the chin, piece y 535-630).
    d.rounded_rectangle([168, 530, 242, 630], radius=18, fill=BODY,
                        outline=SEAM, width=2)
    d.line([(172, 560), (238, 560)], fill=JOINT, width=4)
    d.line([(172, 590), (238, 590)], fill=JOINT, width=4)
    d.polygon([(150, 600), (260, 600), (275, 630), (135, 630)], fill=HI,
              outline=SEAM)
    # Hair under-layer: a cap over the top of the head so no
    # background shows between the locks. It is the SAME colour
    # as the locks (not a grey blob): the locks' dark outlines
    # and highlights are what make the individual tubes visible
    # against it. It sits LOW (top y 70): hair that towers above
    # the head reads as a cage, not as hair.
    d.ellipse([98, 70, 312, 170], fill=TUBE)
    # The locks flow from the hairline DOWN THE SIDES to chin
    # length, following the face oval. The viewer's left is the
    # long side; the viewer's right is the undercut (shorter).
    # Face oval: centre (205, 365), rx 118, ry 178 — the locks
    # stay just outside it, framing the face, never covering it.
    # The locks are roughly PARALLEL, flowing down together —
    # they do NOT fan out from a single crown point, which is
    # what made the old hair read as an arch/cage. They start
    # along the hairline arc (outer locks lower at the temples,
    # inner locks higher at the crown) and hang to chin length.
    # --- long side (viewer's left), chin-length ---
    _curved_tube(d, [(92, 145), (78, 250), (70, 350), (72, 455),
                     (82, 520)], width=22)
    _curved_tube(d, [(112, 125), (96, 230), (88, 330), (90, 435),
                     (98, 525)], width=20)
    _curved_tube(d, [(132, 110), (114, 215), (106, 315), (106, 415),
                     (114, 505)], width=20)
    _curved_tube(d, [(152, 100), (132, 200), (122, 295), (120, 390),
                     (126, 480), (134, 505)], width=20)
    _curved_tube(d, [(172, 92), (150, 190), (138, 280), (134, 365),
                     (138, 450), (146, 495)], width=20)
    _curved_tube(d, [(192, 88), (168, 180), (154, 260), (150, 340),
                     (152, 420), (158, 480)], width=18)
    # --- undercut side (viewer's right), shorter ---
    _curved_tube(d, [(318, 145), (332, 235), (333, 315), (328, 380)],
                 width=22)
    _curved_tube(d, [(298, 125), (314, 215), (320, 295), (316, 365)],
                 width=20)
    _curved_tube(d, [(278, 110), (296, 200), (304, 275), (302, 340)],
                 width=20)
    _curved_tube(d, [(258, 100), (278, 185), (288, 255), (286, 310)],
                 width=18)
    # --- crown locks swept over the top (right to left) ---
    # These give the top of the hair its tube texture — without
    # them the under-layer reads as a smooth helmet. They follow
    # the curve of the under-layer, sweeping from the part on
    # the right across to the long side on the left.
    _curved_tube(d, [(290, 95), (250, 80), (210, 75), (170, 85),
                     (135, 105), (110, 135)], width=20)
    _curved_tube(d, [(300, 115), (260, 95), (215, 88), (175, 95),
                     (140, 115), (118, 150)], width=20)
    _curved_tube(d, [(275, 75), (240, 68), (205, 68), (175, 78),
                     (150, 95)], width=18)
    # The face, masked to its oval (centre (205, 365), rx 118,
    # ry 178 — forehead y 187, chin y 543; the mouth band
    # piece y 475-503 sits inside it, untouched).
    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([87, 187, 323, 543], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(2))
    img.paste(old, (0, 0), mask)
    # Fringe sweeping diagonally across the forehead from the
    # part (upper right) to the lower left, ending at brow level
    # (y ~275) — it must not hide the eyes (y 280-340).
    _curved_tube(d, [(275, 100), (235, 155), (195, 210), (168, 255),
                     (150, 280)], width=24)
    _curved_tube(d, [(245, 90), (205, 145), (170, 200), (148, 250),
                     (136, 275)], width=22)
    _curved_tube(d, [(295, 110), (265, 165), (235, 220), (215, 258)],
                 width=22)
    # Undercut scalp showing on the viewer's right, with circuit
    # lines — the shaved side of the emo undercut.
    d.ellipse([296, 130, 330, 260], fill=(210, 212, 214, 255))
    # Glowing cyber lines on the face itself: forehead, temples
    # and cheeks, never touching the eyes (y 280-340) or the mouth
    # band (y 475-503). Drawn on a layer, blurred for glow.
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    _circuit_trace(gd, [(150, 225), (190, 215), (230, 225), (260, 210)],
                   width=3)
    gd.line([(190, 215), (190, 245)], fill=TEAL, width=3)
    _circuit_trace(gd, [(140, 395), (165, 415), (160, 445)], width=3)
    _circuit_trace(gd, [(285, 390), (260, 410), (265, 440)], width=3)
    # Temple traces: forehead corners down toward the cheeks.
    _circuit_trace(gd, [(130, 240), (150, 260), (150, 285)], width=2)
    _circuit_trace(gd, [(280, 235), (262, 255), (262, 280)], width=2)
    # Undercut scalp circuit lines (on the shaved side).
    _circuit_trace(gd, [(302, 150), (315, 175), (312, 210), (320, 235)],
                   width=2)
    for cx, cy in ((150, 225), (260, 210), (190, 245), (140, 395),
                   (160, 445), (285, 390), (265, 440)):
        gd.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=TEAL)
    glow = glow.filter(ImageFilter.GaussianBlur(1.2))
    img.alpha_composite(glow)
    return img


# ----------------------------------------------------------------------
# Torso — full redraw, no coat
# ----------------------------------------------------------------------

def make_torso():
    W, H = 500, 850
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Silhouette from the half-width table (smooth, symmetric).
    pts = []
    for y in range(0, H + 1, 10):
        pts.append((250 - _half_width(y), y))
    for y in range(H, -1, -10):
        pts.append((250 + _half_width(y), y))
    d.polygon(pts, fill=BODY)
    # Stronger side shading + centre highlight, so the white
    # armour reads as shaped metal, not a blank mannequin.
    # A vertical falloff too: darker toward the bottom.
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    for y in range(0, H, 10):
        w = _half_width(y)
        fall = int(40 + 70 * (y / H))  # 40 at the top, 110 at the bottom
        sd.polygon([(250 - w, y), (250 - w + 30, y),
                    (250 - w + 30, y + 10), (250 - w, y + 10)],
                   fill=(120, 126, 130, fall))
        sd.polygon([(250 + w - 30, y), (250 + w, y),
                    (250 + w, y + 10), (250 + w - 30, y + 10)],
                   fill=(120, 126, 130, fall))
    sd.polygon([(238, 60), (262, 60), (262, 840), (238, 840)],
               fill=(255, 255, 255, 55))
    img.alpha_composite(shade)
    d = ImageDraw.Draw(img)
    d.line(pts, fill=SEAM_DARK, width=3, joint="curve")
    # Neck collar ring at the top.
    d.rounded_rectangle([195, 0, 305, 58], radius=16, fill=HI,
                        outline=SEAM_DARK, width=3)
    d.ellipse([215, 8, 285, 50], outline=JOINT, width=4)
    # Shoulder caps (part of the torso, as before).
    for box in ((8, 20, 118, 100), (382, 20, 492, 100)):
        d.rounded_rectangle(box, radius=24, fill=HI, outline=SEAM_DARK,
                            width=3)
        _rivet(d, box[0] + 22, box[1] + 22)
        _rivet(d, box[2] - 22, box[1] + 22)
        _vent_grid(d, box[0] + 20, box[1] + 55, cols=2, rows=1,
                   slot_w=12, slot_h=5, gap=6)
    # Pec plates — boy-shaped, flat, panel/vent pattern.
    _pec_plate(d, PEC_R)
    _pec_plate(d, PEC_L)
    # Centre seam between the pecs.
    d.line([(250, 95), (250, 275)], fill=SEAM_DARK, width=3)
    # Abdomen plate: vertical seams + vent grille + rivets.
    d.rounded_rectangle([150, 285, 350, 540], radius=20, fill=HI,
                        outline=SEAM_DARK, width=3)
    d.line([(200, 295), (200, 530)], fill=SEAM, width=2)
    d.line([(300, 295), (300, 530)], fill=SEAM, width=2)
    _vent_grid(d, 196, 380, cols=4, rows=2)
    _rivet(d, 175, 310)
    _rivet(d, 325, 310)
    _rivet(d, 175, 515)
    _rivet(d, 325, 515)
    # Waist band (dark, at the narrowest point).
    d.line([(135, 552), (365, 552)], fill=JOINT, width=5)
    # Hip armour flaring to meet the legs.
    d.rounded_rectangle([125, 700, 375, 850], radius=22, fill=BODY,
                        outline=SEAM_DARK, width=3)
    d.line([(190, 710), (190, 845)], fill=SEAM, width=2)
    d.line([(310, 710), (310, 845)], fill=SEAM, width=2)
    _vent_grid(d, 210, 760, cols=3, rows=2)
    _rivet(d, 250, 720)
    # Circuit traces on the chest: thin teal lines with dots,
    # like the reference's glowing green traces.
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    _circuit_trace(gd, [(70, 300), (110, 320), (110, 360)], width=2)
    _circuit_trace(gd, [(430, 300), (390, 320), (390, 360)], width=2)
    _circuit_trace(gd, [(250, 560), (250, 600), (280, 620)], width=2)
    gd.line([(250, 60), (250, 840)], fill=(55, 224, 200, 110), width=3)
    glow = glow.filter(ImageFilter.GaussianBlur(2))
    img.alpha_composite(glow)
    return img


# ----------------------------------------------------------------------
# Legs — full redraw, no coat skirt
# ----------------------------------------------------------------------

def _leg(draw, cx, overlay):
    """One leg (piece coords): thigh plate, dark knee, shin
    plate, dark ankle, robot foot. ``overlay`` is the separate
    translucent-highlight layer (ImageDraw on RGBA replaces
    pixels instead of blending, so highlights must live on
    their own layer and be composited)."""
    # Thigh: y 0-320, width 150.
    draw.rounded_rectangle([cx - 75, 0, cx + 75, 320], radius=30,
                           fill=BODY, outline=SEAM_DARK, width=3)
    draw.line([(cx, 20), (cx, 300)], fill=SEAM, width=2)
    overlay.polygon([(cx + 40, 60), (cx + 70, 60), (cx + 70, 240),
                     (cx + 40, 240)], fill=(255, 255, 255, 70))
    _vent_grid(draw, cx - 60, 120, cols=2, rows=2)
    _rivet(draw, cx - 55, 40)
    _rivet(draw, cx + 55, 40)
    _rivet(draw, cx - 55, 280)
    _rivet(draw, cx + 55, 280)
    # Knee: dark joint ring.
    draw.rounded_rectangle([cx - 62, 315, cx + 62, 365], radius=18,
                           fill=DARK, outline=JOINT, width=2)
    draw.ellipse([cx - 30, 322, cx + 30, 358], outline=SEAM, width=2)
    draw.ellipse([cx - 8, 330, cx + 8, 350], fill=SEAM_DARK)
    # Shin: y 365-640, width 120.
    draw.rounded_rectangle([cx - 60, 360, cx + 60, 645], radius=24,
                           fill=BODY, outline=SEAM_DARK, width=3)
    draw.line([(cx, 380), (cx, 630)], fill=SEAM, width=2)
    overlay.polygon([(cx + 30, 380), (cx + 52, 380), (cx + 52, 630),
                     (cx + 30, 630)], fill=(255, 255, 255, 70))
    _vent_grid(draw, cx - 45, 480, cols=2, rows=2, slot_w=12, slot_h=5,
               gap=6)
    _rivet(draw, cx, 400)
    _rivet(draw, cx, 610)
    # Ankle: dark joint ring.
    draw.rounded_rectangle([cx - 55, 640, cx + 55, 675], radius=12,
                           fill=DARK, outline=JOINT, width=2)
    # Robot foot: pale toe plate, y 660-782.
    draw.rounded_rectangle([cx - 55, 660, cx + 55, 782], radius=18,
                           fill=HI, outline=SEAM_DARK, width=3)
    draw.line([(cx - 18, 700), (cx - 18, 780)], fill=SEAM, width=2)
    draw.line([(cx + 18, 700), (cx + 18, 780)], fill=SEAM, width=2)
    _rivet(draw, cx, 685)


def make_legs():
    W, H = 560, 790
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    _leg(d, 140, od)   # puppet x 420
    _leg(d, 420, od)   # puppet x 700
    img.alpha_composite(overlay)
    return img


# ----------------------------------------------------------------------
# Arms — clean armour, no outside tubes. Drawn left, mirrored.
# ----------------------------------------------------------------------

def make_arm_upper_l():
    W, H = 220, 500
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Shoulder cap at the pivot (115, 105).
    _capsule(d, (115, 95), (73, 417), 95, BODY, outline=SEAM_DARK)
    d.ellipse([115 - 50, 105 - 50, 115 + 50, 105 + 50], fill=HI,
              outline=SEAM_DARK, width=3)
    d.ellipse([115 - 34, 105 - 34, 115 + 34, 105 + 34], outline=SEAM,
              width=2)
    _rivet(d, 115, 105)
    # Panel seam along the arm + rivets.
    d.line([(108, 170), (80, 380)], fill=SEAM, width=2)
    d.line([(122, 170), (96, 380)], fill=SEAM, width=2)
    _rivet(d, 100, 220)
    _rivet(d, 90, 320)
    # Small vent grille on the upper arm.
    _vent_grid(d, 82, 250, cols=2, rows=2, slot_w=10, slot_h=5, gap=5)
    # Dark elbow ring at the pivot end.
    d.line([(38, 395), (112, 410)], fill=JOINT, width=10)
    return img


def make_arm_fore_l():
    W, H = 170, 400
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Elbow pivot (83, 77) to wrist (42, 390).
    _capsule(d, (83, 70), (42, 390), 80, BODY, outline=SEAM_DARK)
    # Dark elbow joint ring at the top, dark wrist ring at the bottom.
    d.line([(48, 78), (118, 72)], fill=JOINT, width=12)
    d.line([(12, 372), (76, 386)], fill=JOINT, width=10)
    d.line([(78, 140), (52, 330)], fill=SEAM, width=2)
    _rivet(d, 66, 220)
    _rivet(d, 60, 300)
    return img


# ----------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------

def main():
    NEW_PIECES.mkdir(parents=True, exist_ok=True)
    made = {}
    made["wren_head.png"] = make_head()
    made["wren_torso.png"] = make_torso()
    made["wren_legs.png"] = make_legs()
    made["wren_arm_upper_l.png"] = make_arm_upper_l()
    made["wren_arm_fore_l.png"] = make_arm_fore_l()
    made["wren_arm_upper_r.png"] = ImageOps.mirror(
        made["wren_arm_upper_l.png"])
    made["wren_arm_fore_r.png"] = ImageOps.mirror(
        made["wren_arm_fore_l.png"])
    for name, im in made.items():
        path = NEW_PIECES / name
        im.save(path)
        print("wrote %s (%dx%d)" % (path, im.width, im.height))
    # Hands, thumbs-up hand and mouth: byte-copies of the old pieces.
    for name in ("wren_hand_l.png", "wren_hand_r.png",
                 "wren_hand_r_thumbup.png", "wren_mouth.png"):
        shutil.copyfile(OLD_PIECES / name, NEW_PIECES / name)
        print("copied %s" % (NEW_PIECES / name))


if __name__ == "__main__":
    main()
