"""Wren pieced avatar — forward kinematics + renderer + panel.

Adapted from the Neuro Sentin PC ``avatar_pieces.py`` module (same FK,
same ``frame_state`` structure, same pose timing, same wave staging,
same expression picker, same lips-only mouth) but for Wren's own rig:
puppet 1120x2240, Wren piece rects/pivots/joints from MEASUREMENTS.md,
and Wren's pose angles, solved for Wren's joints by
``solve_poses_wren.py``. The Neuro Sentin angles were solved for a
different body and are NOT reused here.

Two variants (V37): the NEW body (default) and the ORIGINAL Signal
Wren body, switched by the Original/New control on the Chat tab
(stored setting ``avatar_variant``, "new" / "signal", default
"new"). The new body is a native re-implementation in Wren PC's
own pieced-PNG system — emo undercut, chin-length pure cyber tube
locks with a fringe over one eye, glowing cyber lines on the same
face, pale white panel/vent body, boy-shaped chest, clean arms and
legs, no coat (see ``generate_new_body.py``). The original body is
the Signal Wren art that shipped before, kept intact in
``pieces/`` so the switch can always go back.

Pieces live in ``pieces/`` (original Signal Wren, 11 files: legs,
torso, head, lips-only mouth, two arms of three pieces each, plus
a second right hand — a fist, thumb up — for the thumbs-up pose)
and in ``pieces_new/`` (the new body, same 11 filenames; hands,
thumbs-up hand and mouth are byte-copies of the originals).
``pieces/`` is never edited — the pieces-on-disk test pins it
byte-identical to the design tree.

Rules carried over from the reference module — do not re-break them:

1. LIPS-ONLY MOUTH. The face does NOT move when it talks — just the
   moving lips. There is NO jaw piece anywhere in this module, in
   ``pieces/``, or in the render path. The mouth piece is lips only,
   centred at source (563, 504), drawn ABOVE the head; the head has
   the mouth filled so at rest the composite matches the source.
   While speaking the lips stretch open vertically (scaleY, pivot at
   the top edge of the lips); the head, chin and face stay still.
2. THUMBS UP needs its own hand piece (``wren_hand_r_thumbup``):
   the rigid normal hand CANNOT make a thumbs up by rotating — its
   thumb lies along the hand. The swap is state-driven: the thumb-up
   hand shows only while the THUMBS pose is the current pose, and
   every restore path gives the normal hand back. CONVENTION NOTE:
   Worker B picked hand total "-90" in PIL ``Image.rotate()`` terms
   (positive = counter-clockwise); this rig's FK and renderer use the
   opposite sign (positive = visually clockwise), so Worker B's -90
   IS +90 here. Proven by the render, not assumed: total -90 in FK
   terms points the fingers RIGHT and the thumb DOWN, while +90 puts
   the thumb straight up (see DEMO_NOTES.md). +80 leans the thumb
   left, +100 leans it right (mirrored from Worker B's -80/-100 for
   the same reason).
3. FK MATH. The wrist is the elbow PLUS the rest forearm vector
   rotated by the total angle (shoulder + bend). Rotating the old
   wrist point about the new elbow is the old v2 bug — do not do that.
4. THINK-FIRST FOR POSES. The cut pieces can only do what their
   geometry allows. The three PARTIAL poses are partial by design
   and are labelled honestly here and in DEMO_NOTES.md:
   - shrug: arms lift ~27 deg at the shoulders, elbows flare out.
     The shoulder caps are part of the torso and cannot rise, so
     there is no true shoulder lift — it reads as "arms lifted",
     not a full shrug.
   - point: pointing ACROSS the body (right hand to the opposite
     chest, fingers left). A straight horizontal outward point is
     impossible — the wrist would land off-frame.
   - open: bent-elbow welcoming version (upper arms out ~30 deg,
     forearms up, hands at head height). A straight T-spread is
     impossible — the wrists would land off-frame both sides.
   The thinking pose was re-solved twice. First attempt wrist
   (700, 490) puts the hand behind the head piece's hair tubes
   (right edge x~724-733 at y480-560), so the hand is completely
   hidden. Second attempt wrist (745, 540), elbow across the chest
   (the PC-think pattern), put the hand on the SIDE of the head —
   Bunny tested it on her phone: looks funny. The shipped version
   puts the hand UNDER the chin, fingers UP (classic thinker):
   wrist (560, 700), elbow low at the waist, palm cupping the
   chin from below. Fingers pointing up work here because the
   hand sits below the chin — the fingertips reach the chin
   without disappearing behind the head.
5. FEET PLANTED. Idle is breathing torso + head tilt + weight shift
   about the feet + small arm sway. Nothing bobs the whole body up
   and down.
6. POSE INTERPOLATION. A pose does NOT interpolate its angles
   linearly: for shrug, open and thumbs a straight angle
   interpolation swings the wrist (and then the whole hand, up to
   ~9000 opaque pixels) past the frame edge mid-pose, even though
   both endpoints are in frame (proven by the 101-step sweep in
   ``solve_poses_wren.py``). Those three poses use a FOLD-FIRST
   staging instead: the elbow folds first with the shoulder still
   (plus a small 8 deg inward counter-rotation that keeps the wrist
   off the frame edge), the hand turns to its final orientation
   early (open holds fingers-UP through the fold and only turns
   them outward as the arms rise), then the shoulder raises. The
   other six poses interpolate linearly — their sweep is clean.
   The wave keeps its own staged raise (see ``wave_angles``).

Offline, no model, no download, no network: pure PIL compositing.
No personal names anywhere in this file.
"""
import math
import random
import time
from pathlib import Path

from PIL import Image

BG = "#080709"          # Void Black — must match the app background exactly
PUPPET_W, PUPPET_H = 1120, 2240   # Wren source-art puppet space, pixels

AVATAR_SWITCH = "avatar"      # Wren key (the PC companion used "avatar_pieces")
MOTION_SWITCH = "avatar_motion"

# Avatar variants (V37): "new" is the new body (default — friendlier,
# Bunny Nov 19 ~23:26), "signal" is the original Signal Wren body.
# The stored setting is ``avatar_variant`` (gui/switches_info.py);
# the UI labels are "New" / "Original" (Bunny's exact words).
AVATAR_VARIANTS = ("new", "signal")
DEFAULT_VARIANT = "new"
VARIANT_DIRS = {"new": "pieces_new", "signal": "pieces"}


def normalize_variant(variant):
    """A stored variant value, or the default ("new") when it is
    unknown or missing."""
    return variant if variant in AVATAR_VARIANTS else DEFAULT_VARIANT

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
# NOTE: there is deliberately NO "jaw" piece. Lips only.

# PieceSpec: (srcX, srcY, srcW, srcH, pivotSrcX, pivotSrcY) in puppet
# coords. The pivot is the point the piece rotates about.
#
# REBUILT 2026-11-21 (Bunny ordered a total rebuild from her chosen
# reference art — the PIL-drawn New avatar still looked wrong to
# her). The pieces are cut from the reference full-body render
# (gui/avatar/rebuild_new_body_from_reference.py), and the geometry
# is re-derived from that art: it has different proportions from
# the old puppet (smaller head, shorter torso, longer legs), so the
# rects, pivots and joints below are all new. Pose targets and
# angles are re-solved for this body (see POSES).
SPECS = {
    "legs": (280, 1100, 560, 940, 560, 1986),
    "torso": (311, 400, 500, 850, 560, 650),
    "armUpperL": (280, 400, 220, 400, 386, 456),
    "armForeL": (270, 680, 170, 360, 356, 726),
    "handL": (265, 980, 85, 210, 316, 996),
    "armUpperR": (620, 400, 220, 400, 736, 456),
    "armForeR": (680, 680, 170, 360, 756, 726),
    "handR": (770, 980, 85, 210, 806, 996),
    "head": (360, 20, 410, 480, 560, 374),
    # Lip-region crop (lips + surrounding skin, opaque): at rest it
    # aligns pixel-perfect with the same lips in the head piece
    # (invisible); it stretches open downward when speaking.
    # The reference lips are a muted mauve, barely redder than the
    # pale skin, so a colour-threshold lips-only cut finds nothing.
    "mouth": (510, 282, 80, 28, 550, 282),
}
# The thumbs-up hand is WIDER than the normal right hand (150 px) so
# the fist + thumb fit left of the wrist pivot; same pivot. Byte-copy
# of the old piece — the reference has no thumbs-up pose.
SPECS["handRThumbup"] = (710, 980, 150, 166, 806, 996)

# Z-order: the head draws ABOVE the hands (so thinking fingers pointing
# up would hide behind the face — which is why the thinking pose points
# them DOWN), arms above the torso.
Z_ORDER = ("legs", "torso", "armUpperL", "armForeL", "handL",
           "armUpperR", "armForeR", "handR", "head", "mouth")

# Rest joints (puppet coords), measured from the reference art
# (rebuild 2026-11-21 — see SPECS note above).
SHOULDER_L = (386.0, 456.0)
ELBOW_L0 = (356.0, 726.0)
WRIST_L0 = (316.0, 996.0)
SHOULDER_R = (736.0, 456.0)
ELBOW_R0 = (756.0, 726.0)
WRIST_R0 = (806.0, 996.0)
NECK = (560.0, 374.0)            # head pivot
MOUTH_C0 = (550.0, 296.0)        # lips' rest centre
WAIST = (560.0, 650.0)           # torso breathing pivot
FEET = (560.0, 1986.0)           # weight-shift pivot (feet stay planted)
SHADOW_RECT = (450, 1995, 250, 40)   # soft shadow under the boots

# The ORIGINAL (Signal Wren) geometry — the old puppet the
# original pieces were cut for. The rebuild changed SPECS/joints
# to the reference body's proportions, so the signal variant
# keeps its OWN geometry here (it must not move: Bunny confirmed
# the Original works perfectly). frame_state and the renderer
# select by variant (see _geometry_for).
SIGNAL_SPECS = {
    "legs": (280, 1450, 560, 790, 560, 2190),
    "torso": (311, 600, 500, 850, 560, 1180),
    "armUpperL": (280, 560, 220, 500, 395, 665),
    "armForeL": (270, 900, 170, 400, 353, 977),
    "handL": (265, 1280, 85, 150, 312, 1290),
    "armUpperR": (620, 560, 220, 500, 725, 665),
    "armForeR": (680, 900, 170, 400, 767, 977),
    "handR": (770, 1280, 90, 150, 808, 1290),
    "head": (360, 20, 410, 630, 560, 635),
    "mouth": (524, 495, 80, 28, 563, 495),
    "handRThumbup": (710, 1264, 150, 166, 808, 1290),
}
SIGNAL_SHOULDER_L = (395.0, 665.0)
SIGNAL_ELBOW_L0 = (353.0, 977.0)
SIGNAL_WRIST_L0 = (312.0, 1290.0)
SIGNAL_SHOULDER_R = (725.0, 665.0)
SIGNAL_ELBOW_R0 = (767.0, 977.0)
SIGNAL_WRIST_R0 = (808.0, 1290.0)
SIGNAL_NECK = (560.0, 635.0)
SIGNAL_MOUTH_C0 = (563.0, 504.0)
SIGNAL_WAIST = (560.0, 1180.0)
SIGNAL_FEET = (560.0, 2190.0)
SIGNAL_SHADOW_RECT = (396, 2140, 327, 50)


def _geometry_for(variant):
    """(specs, joints) for a variant. Joints is a dict with the
    same keys as the module-level joint constants."""
    if normalize_variant(variant) == "signal":
        return SIGNAL_SPECS, {
            "shoulder_l": SIGNAL_SHOULDER_L,
            "elbow_l0": SIGNAL_ELBOW_L0,
            "wrist_l0": SIGNAL_WRIST_L0,
            "shoulder_r": SIGNAL_SHOULDER_R,
            "elbow_r0": SIGNAL_ELBOW_R0,
            "wrist_r0": SIGNAL_WRIST_R0,
            "neck": SIGNAL_NECK,
            "mouth_c0": SIGNAL_MOUTH_C0,
            "waist": SIGNAL_WAIST,
            "feet": SIGNAL_FEET,
            "shadow_rect": SIGNAL_SHADOW_RECT,
        }
    return SPECS, {
        "shoulder_l": SHOULDER_L,
        "elbow_l0": ELBOW_L0,
        "wrist_l0": WRIST_L0,
        "shoulder_r": SHOULDER_R,
        "elbow_r0": ELBOW_R0,
        "wrist_r0": WRIST_R0,
        "neck": NECK,
        "mouth_c0": MOUTH_C0,
        "waist": WAIST,
        "feet": FEET,
        "shadow_rect": SHADOW_RECT,
    }

UPPER_LEN = math.hypot(ELBOW_R0[0] - SHOULDER_R[0],
                       ELBOW_R0[1] - SHOULDER_R[1])
FORE_LEN = math.hypot(WRIST_R0[0] - ELBOW_R0[0],
                      WRIST_R0[1] - ELBOW_R0[1])

IDLE_CYCLE_MS = 12000   # idle motion repeats over a 12s cycle
POSE_MS = 3200          # a pose: ease in ~0.6s, hold ~2s, ease out ~0.6s
WAVE_MS = 2600          # the wave lasts 2.6s
MOUTH_CYCLE_MS = 190    # lips open/close cycle while speaking


# ----------------------------------------------------------------------
# Pure FK (no PIL, no Tk — unit-testable headless)
# ----------------------------------------------------------------------

def rotate_point(pivot, point, degrees):
    """Rotate ``point`` about ``pivot`` by degrees (y-down rotation:
    positive = visually clockwise)."""
    rad = math.radians(degrees)
    c, s = math.cos(rad), math.sin(rad)
    dx, dy = point[0] - pivot[0], point[1] - pivot[1]
    return (pivot[0] + dx * c - dy * s, pivot[1] + dx * s + dy * c)


def rotate_vec(dx, dy, degrees):
    """Rotate a bare vector (dx, dy) by degrees."""
    rad = math.radians(degrees)
    c, s = math.cos(rad), math.sin(rad)
    return (dx * c - dy * s, dx * s + dy * c)


def wrap180(a):
    return ((a + 180.0) % 360.0) - 180.0


def solve_arm(shoulder, elbow0, wrist0, shoulder_angle, elbow_bend):
    """Forward kinematics for one arm chain.

    The elbow is the rest elbow rotated about the shoulder. The wrist
    is the elbow PLUS the rest forearm vector (wrist0 - elbow0)
    rotated by the TOTAL angle (shoulder + bend). Rotating the old
    wrist point about the new elbow is the v2 bug — do not do that.
    Returns (elbow, wrist).
    """
    elbow = rotate_point(shoulder, elbow0, shoulder_angle)
    fore = rotate_vec(wrist0[0] - elbow0[0], wrist0[1] - elbow0[1],
                      shoulder_angle + elbow_bend)
    return elbow, (elbow[0] + fore[0], elbow[1] + fore[1])


# ----------------------------------------------------------------------
# Idle motion: pure functions of time (12s cycle, feet planted)
# ----------------------------------------------------------------------

def _phase(t_ms):
    return (t_ms % IDLE_CYCLE_MS) / IDLE_CYCLE_MS


def idle_torso_breath(t_ms):
    """Breathing torso scaleY, pivot at the waist (1.0 .. 1.012)."""
    t = _phase(t_ms) * 2 * math.pi
    return 1.0 + 0.012 * (0.5 + 0.5 * math.sin(t * 3.75))


def idle_head_tilt(t_ms):
    """Slow head tilt in degrees, pivot at the neck (+-2.2)."""
    t = _phase(t_ms) * 2 * math.pi
    return 2.2 * math.sin(t * 2.35 + 1.3)


def idle_shift_rot(t_ms):
    """Weight shift: whole-puppet rotation in degrees, pivot at the feet."""
    t = _phase(t_ms) * 2 * math.pi
    return 0.7 * math.sin(t * 2.0)


def idle_shift_x(t_ms):
    """Weight shift: whole-puppet sideways shift, puppet pixels."""
    t = _phase(t_ms) * 2 * math.pi
    return 3.0 * math.sin(t * 2.0)


def idle_arm_sway_l(t_ms):
    """Left arm's own idle sway: (shoulder, elbow, wrist) in degrees."""
    t = _phase(t_ms) * 2 * math.pi
    return (2.0 * math.sin(t * 2.8 + 2.0),
            3.0 * math.sin(t * 2.8 + 2.6),
            2.0 * math.sin(t * 2.8 + 3.0))


def idle_arm_sway_r(t_ms):
    """Right arm's own idle sway: (shoulder, elbow, wrist) in degrees."""
    t = _phase(t_ms) * 2 * math.pi
    return (2.0 * math.sin(t * 2.55 + 0.5),
            3.0 * math.sin(t * 2.55 + 1.1),
            2.0 * math.sin(t * 2.55 + 1.7))


# ----------------------------------------------------------------------
# Pose timing
# ----------------------------------------------------------------------

def ease_in_out(t):
    c = max(0.0, min(1.0, t))
    return c * c * (3.0 - 2.0 * c)


def pose_amount(p):
    """Pose amount 0..1 over progress p (0..1, total 3.2s):
    ease in 0-0.1875, hold, ease out 0.8125-1."""
    if p < 0.1875:
        return ease_in_out(p / 0.1875)
    if p < 0.8125:
        return 1.0
    return 1.0 - ease_in_out((p - 0.8125) / 0.1875)


def clap_open(p):
    """Clap: 3 meet/part cycles over the hold (0 = hands meet, 1 = apart)."""
    if p < 0.1875 or p > 0.8125:
        return 0.0
    clap_t = (p - 0.1875) / 0.625
    return 0.5 - 0.5 * math.cos(clap_t * 3.0 * 2.0 * math.pi)


# Wave finals, solved for the rebuilt body's joints: wrist
# (850, 250) beside the head and clear of the hair, elbow
# (1006, 476). Re-solved 2026-11-21.
WAVE_SHOULDER = -81.53
WAVE_BEND = -122.6
WAVE_WRIST = 24.3


def wave_angles(p, variant="new"):
    """Wave (right arm only, 2.6s): returns (shoulder, elbow, wrist,
    raise 0..1). The arm raises OUT to the side, forearm up, hand
    beside the head, fingers up, wagging +-25 deg. ``variant``
    selects the finals (the two bodies have different joints).

    The raise is STAGED: stage 1 (raise 0..0.5) bends the elbow with
    the shoulder still; stage 2 (raise 0.5..1) raises the shoulder
    with the elbow already bent. A straight interpolation sweeps the
    hand past the frame edge mid-raise. The hand's TOTAL rotation
    eases 0 -> 180 over the FIRST HALF of the raise (not the whole
    raise as in the PC module): Wren's forearm sweeps further right
    mid-raise, and with the PC's slow hand the fingers still pointed
    right and spilled 75px past the frame at raise 0.30. Fingers-up
    early keeps the hand in frame. Frame-checked over 51 steps, wag
    extremes included: zero opaque pixels out.
    """
    if p < 0.15:
        raise_env = ease_in_out(p / 0.15)
    elif p < 0.7:
        raise_env = 1.0
    else:
        raise_env = 1.0 - ease_in_out((p - 0.7) / 0.3)
    if normalize_variant(variant) == "signal":
        _ws, _wb = SIGNAL_WAVE_SHOULDER, SIGNAL_WAVE_BEND
    else:
        _ws, _wb = WAVE_SHOULDER, WAVE_BEND
    if raise_env <= 0.5:
        shoulder, elbow = 0.0, _wb * (raise_env / 0.5)
    else:
        shoulder = _ws * ((raise_env - 0.5) / 0.5)
        elbow = _wb
    total = 180.0 * ease_in_out(min(1.0, raise_env / 0.5))
    if 0.15 <= p <= 0.7:
        wag = 25.0 * math.sin((p - 0.15) / 0.55 * 3.0 * 2.0 * math.pi)
    else:
        wag = 0.0
    wrist = total + wag - (shoulder + elbow)
    return shoulder, elbow, wrist, raise_env


# ----------------------------------------------------------------------
# Mouth (lips only — the face never moves)
# ----------------------------------------------------------------------

def mouth_open01(t_ms):
    """Lips openness 0..1: a ~190ms open/close cycle. Pure function
    of time so it is unit-testable; the panel only calls it while
    speaking."""
    return 0.5 - 0.5 * math.cos(2.0 * math.pi * (t_ms % MOUTH_CYCLE_MS)
                                / MOUTH_CYCLE_MS)


def mouth_scale_y(open01):
    """Lips stretch open vertically (scaleY, pivot at the top edge)."""
    return 1.0 + open01 * 0.65


def estimate_speak_ms(text_length):
    """Estimated speaking time for the mouth fallback: ~15 characters
    per second, minimum 1.5s. The lips start the moment speak starts
    and stop on TTS done — or when this estimate elapses, whichever
    comes first, so a lost done callback can never leave the lips
    cycling forever."""
    return max(1500, text_length * 1000 // 15)


# ----------------------------------------------------------------------
# Expressions + poses (solved for Wren's joints — see solve_poses_wren.py)
# ----------------------------------------------------------------------

# The nine expressions + the wave, in the reference module's enum order
# (the random path indexes into this order — keep it stable).
EXPRESSIONS = ("shrug", "folded", "hips", "thumbs", "point", "clap",
               "think", "open", "heart", "wave")
POSE_NAMES = EXPRESSIONS[:-1]          # the nine arm poses (wave is separate)
WAVE = "wave"

# ArmPose: (shoulderL, elbowL, wristL, shoulderR, elbowR, wristR,
#           head_tilt, clap). Angles in degrees.
POSES = {
    # Shrug — PARTIAL, arm-raise only (see module docstring rule 4):
    # shoulders out, forearms folded up, hands at chest height,
    # fingers up. Wrists (120, 550)/(1000, 550). Reads as "arms
    # lifted", not a full shrug — the shoulder caps cannot rise.
    # Re-solved for the rebuilt body (2026-11-21).
    "shrug": (5.17, 115.52, 55.81, -6.41, -111.91, -58.18, 0.0, False),
    # Folded arms — crossed over the chest, hands to the opposite
    # chest, fingertips showing past the opposite arm. REBUILT
    # body (2026-11-21): the new chest at fold height (puppet
    # y 580) spans x 390-720, so the wrists (601, 580)/(519, 580)
    # sit ~119/129 px inside the chest side edges and the
    # fingertips reach the chest edges. Elbows low, pointing down.
    "folded": (-3.21, -127.87, 41.08, 0.98, 131.71, -42.69, 0.0, False),
    # Hands on hips — elbows flared out, hands ON the hips at the
    # sides of the waist, fingers down. REBUILT body (2026-11-21):
    # the new waist at y 680 spans x ~390-730, so the wrists
    # (375, 680)/(745, 680) sit just OUTSIDE the waist edges,
    # and the hands hang down along the hip sides. Elbows flared.
    "hips": (62.45, -133.45, 91.0, -64.7, 137.72, -93.02, 0.0, False),
    # Thumbs up — CLASSIC: upper arm relaxed slightly out, elbow
    # bent ~90 deg, forearm vertical, hand at upper-chest/shoulder
    # height, thumb up. Elbow bent, wrist (850, 480).
    # Needs the thumbs-up hand piece.
    "thumbs": (0.0, 0.0, 0.0, 5.64, -149.09, -126.55, 0.0, False),
    # Pointing ACROSS the body (the shipped variant — straight
    # outward is impossible): right hand to the opposite chest,
    # fingers left. Elbow bent, wrist (430, 550).
    "point": (0.0, 0.0, 0.0, 22.55, 114.36, -46.91, 0.0, False),
    # Clapping — hands meet at centre chest, part and meet 3 times
    # during the hold. Meet wrists (560, 550)/(560, 550); apart
    # (538, 580)/(582, 580).
    "clap": (1.09, -139.5, 48.41, -3.45, 143.34, -49.89, 0.0, True),
    # Thinking — hand UNDER the chin, fingers UP (classic thinker,
    # see rule 4): elbow low at the waist, forearm rising to the
    # chin, palm cupping the chin from below. Wrist (560, 420),
    # elbow low. Head tilts +7 deg toward the hand.
    "think": (0.0, 0.0, 0.0, 33.87, 147.79, -1.66, 7.0, False),
    # Open arms — PARTIAL, bent-elbow welcoming version (see rule 4):
    # upper arms out, forearms up, hands at head height,
    # fingers outward. Wrists (200, 300)/(920, 300).
    "open": (59.84, 124.97, -94.81, -61.48, -121.25, 92.73, 0.0, False),
    # Hand on heart — hand flat over the heart (the left chest),
    # fingers up-left. REBUILT body (2026-11-21): the left pec
    # (viewer's right) spans x ~620-720, y 500-650, so the wrist
    # (620, 600) puts the palm on the pec. Hand total 52.9
    # (fingers up-left, as before).
    "heart": (0.0, 0.0, 0.0, -28.21, 146.63, 41.58, 0.0, False),
}

# The ORIGINAL (Signal Wren) pose entries — the old ("signal")
# table keeps the old angles, solved for the OLD coat body.
# These are the entries Bunny confirmed on her phone via the
# Signal Wren tester v2 (Nov 20 ~00:31). Since the rebuild
# (2026-11-21) changed POSES to the new body's angles, EVERY pose
# is listed here now (not just the ones that differed before):
# the signal body keeps its own angles for all nine poses.
SIGNAL_POSES = {
    # Shrug on the OLD coat body (same angles as the old POSES —
    # the shrug was identical in both variants before the rebuild).
    "shrug": (27.0, 124.5, 25.0, -27.0, -124.5, -25.0, 0.0, False),
    # Hips on the OLD coat body: the coat at y 1080 spans
    # x ~404-716, so the wrists (375, 1080)/(745, 1080) sit just
    # outside the coat's side edges. Elbows (148, 860)/(972, 860).
    "hips": (43.96, -97.35, 73.39, -43.96, 97.35, -73.39, 0.0, False),
    # Folded on the OLD coat body: wrists (630, 860)/(500, 860)
    # tuck the hands in toward the centre. Elbows
    # (336, 974)/(795, 972).
    "folded": (3.19, -121.86, 28.67, -5.21, 123.44, -28.22, 0.0, False),
    # Thumbs up on the OLD coat body (same as the old POSES).
    "thumbs": (0.0, 0.0, 0.0, -30.0, -141.9, -98.1, 0.0, False),
    # Point on the OLD coat body (same as the old POSES).
    "point": (0.0, 0.0, 0.0, 30.8, 114.64, -55.44, 0.0, False),
    # Clap on the OLD coat body (same as the old POSES).
    "clap": (8.84, -142.59, 43.75, -8.84, 142.59, -43.75, 0.0, True),
    # Think on the OLD coat body (same as the old POSES).
    "think": (0.0, 0.0, 0.0, 10.93, 148.76, 20.31, 7.0, False),
    # Open on the OLD coat body (same as the old POSES).
    "open": (30.0, 140.0, -80.0, -30.0, -140.0, 80.0, 0.0, False),
    # Heart on the OLD coat body: wrist (620, 800) over the left
    # chest. Hand total 160. Elbow (913, 918).
    "heart": (0.0, 0.0, 0.0, -29.00, 148.32, 40.68, 0.0, False),
}


def _poses_for(variant):
    """The pose table for a variant: POSES (new body) overlaid
    with SIGNAL_POSES for the original body."""
    if normalize_variant(variant) == "signal":
        merged = dict(POSES)
        merged.update(SIGNAL_POSES)
        return merged
    return POSES

# Published wrist targets at full pose (from the solver), used by the
# FK tests: the wrist lands on target within 1px. These are the
# REBUILT body targets (2026-11-21); SIGNAL_POSE_WRIST_TARGETS
# holds the original body's.
POSE_WRIST_TARGETS = {
    "shrug": ((120.0, 550.0), (1000.0, 550.0)),
    "folded": ((601.0, 580.0), (519.0, 580.0)),
    "hips": ((375.0, 680.0), (745.0, 680.0)),
    "thumbs": (None, (850.0, 480.0)),
    "point": (None, (430.0, 550.0)),
    "clap": ((541.1, 578.8), (579.0, 579.1)),   # apart at hold-mid;
    # meet (560, 550)/(560, 550) is at hold start/end, checked separately
    "think": (None, (560.0, 420.0)),
    "open": ((200.0, 300.0), (920.0, 300.0)),
    "heart": (None, (620.0, 600.0)),
}
# Original (Signal Wren) wrist targets — the old body's targets
# for ALL nine poses (the signal body keeps its own targets now
# that POSE_WRIST_TARGETS holds the rebuilt body's).
SIGNAL_POSE_WRIST_TARGETS = {
    "shrug": ((102.6, 629.3), (1017.4, 629.3)),
    "folded": ((630.0, 860.0), (500.0, 860.0)),
    "hips": ((375.0, 1080.0), (745.0, 1080.0)),
    "thumbs": (None, (920.9, 598.5)),
    "point": (None, (390.0, 720.0)),
    "clap": ((537.5, 806.9), (582.5, 806.9)),   # apart at hold-mid;
    # meet (560, 780)/(560, 780) is at hold start/end
    "think": (None, (560.0, 700.0)),
    "open": ((188.7, 598.8), (931.3, 598.8)),
    "heart": (None, (620.0, 800.0)),
}
SIGNAL_CLAP_MEET = ((560.0, 780.0), (560.0, 780.0))
SIGNAL_WAVE_WRIST_TARGET = (870.0, 445.0)
SIGNAL_WAVE_SHOULDER = -73.5
SIGNAL_WAVE_BEND = -130.8
CLAP_MEET = ((560.0, 550.0), (560.0, 550.0))
WAVE_WRIST_TARGET = (850.0, 250.0)

# Fold-first staging (rule 6): poses whose straight angle
# interpolation swings the hand past the frame edge mid-pose.
# FOLD_POSES maps pose -> (fold_total_L, fold_total_R): the hand total
# held while the elbow folds. "open" holds fingers-UP (180) through
# the fold and only turns them outward as the arms rise — its final
# total (90, fingers out) would spill while the wrist is near the
# edge. The 8 deg inward counter-rotation (FOLD_DIP) keeps the wrist
# off the frame edge while the elbow folds.
FOLD_POSES = {
    "shrug": (176.5, -176.5),
    "open": (180.0, -180.0),
    "thumbs": (0.0, 90.0),
}
FOLD_DIP = 8.0       # inward counter-rotation during the fold, degrees
FOLD_TOTAL_RAMP = 0.25  # hand total reaches its fold value by amount 0.25


def _fold_first_arm(s_f, b_f, w_f, fold_total, a):
    """One arm's angles under fold-first staging at pose amount a."""
    t_f = wrap180(s_f + b_f + w_f)
    bf = min(1.0, a / 0.5)
    if a <= 0.5:
        if s_f == 0.0:
            s = 0.0
        else:
            s = (-1.0 if s_f >= 0 else 1.0) * FOLD_DIP * math.sin(math.pi * bf)
        total = fold_total * ease_in_out(min(1.0, a / FOLD_TOTAL_RAMP))
    else:
        s = s_f * ((a - 0.5) / 0.5)
        total = fold_total + (t_f - fold_total) * ease_in_out((a - 0.5) / 0.5)
    b = b_f * bf
    w = wrap180(total - (s + b))
    return (s, b, w)


def pose_arm_angles(name, p, variant="new"):
    """Arm angles (L triple, R triple) and extra head tilt for pose
    ``name`` at progress p (0..1). Blends from rest by pose_amount(p);
    the idle sway is OFF for both arms while a pose runs. Shrug,
    open and thumbs use fold-first staging (rule 6); the rest
    interpolate their angles linearly, which their sweep proves
    frame-safe. ``variant`` selects the pose table: "new" (default)
    or "signal" (the original body — hips/heart/folded differ)."""
    sl, el, wl, sr, er, wr, tilt, clap = _poses_for(variant)[name]
    a = pose_amount(p)
    if name in FOLD_POSES:
        fold_l, fold_r = FOLD_POSES[name]
        angles_l = _fold_first_arm(sl, el, wl, fold_l, a)
        angles_r = _fold_first_arm(sr, er, wr, fold_r, a)
    else:
        angles_l = (sl * a, el * a, wl * a)
        angles_r = (sr * a, er * a, wr * a)
    if clap:
        o = clap_open(p)
        angles_l = (angles_l[0] + 10.0 * o, angles_l[1], angles_l[2])
        angles_r = (angles_r[0] - 10.0 * o, angles_r[1], angles_r[2])
    return (angles_l, angles_r, tilt * a)


def hand_piece_for(pose_name):
    """Which right-hand piece shows for a pose. The thumbs-up hand
    shows ONLY while the THUMBS pose is the current pose — never at
    rest, never in any other pose, never during the wave."""
    return "handRThumbup" if pose_name == "thumbs" else "handR"


# ----------------------------------------------------------------------
# Expression picker (same wiring as the reference module)
# ----------------------------------------------------------------------

RANDOM_CHANCE = 1.0 / 8.0    # about 1 in 8 ordinary replies
MIN_GAP_MS = 4000            # minimum gap between expressions (pose is 3.2s)


def strong_match(reply_text):
    """The "really expressive" moments: the reply itself calls for a
    particular expression. First match wins. Returns None for an
    ordinary reply (the 1/8 roll decides those).

    Reads ONLY the companion's own reply text — never the owner's
    message.
    """
    t = reply_text.lower().strip()
    if ("i don't know" in t or "i do not know" in t or "no idea" in t
            or "not sure" in t or "can't find that" in t
            or "cannot find that" in t):
        return "shrug"
    if ("let me think" in t or "thinking about" in t
            or "working that out" in t or "working it out" in t
            or "figuring it out" in t or "figuring that out" in t
            or "let me work that out" in t):
        return "think"
    if ("you're right" in t or "you are right" in t or "got it" in t
            or "good call" in t or "that makes sense" in t
            or "you got it" in t
            or ("exactly" in t and "not exactly" not in t)):
        return "thumbs"
    greeting = (t.startswith("hey") or t.startswith("hello")
                or t.startswith("hi ") or t == "hi"
                or t.startswith("hiya") or t.startswith("good morning")
                or t.startswith("good afternoon")
                or t.startswith("good evening"))
    if greeting and len(reply_text) < 100:
        return "wave"
    if ("well done" in t or "you did it" in t or "congratulations" in t
            or "brilliant" in t or "amazing" in t or "wonderful" in t
            or "nicely done" in t or "yay" in t):
        return "clap"
    if ("i promise" in t or "i mean it" in t or "i really mean" in t
            or "i mean that" in t or "from the bottom of my heart" in t
            or "i swear" in t):
        return "heart"
    if ("look at" in t or "see that" in t or "over there" in t
            or "check out" in t or "take a look" in t
            or "look here" in t or "see this" in t):
        return "point"
    if ("nope" in t or "not doing that" in t or "i won't" in t
            or "i refuse" in t or "absolutely not" in t):
        return "folded"
    if ("i did it" in t or "all done" in t or "all sorted" in t
            or "nailed it" in t or "finished!" in t):
        return "hips"
    if ("welcome back" in t or "welcome home" in t
            or "good to see you" in t or "come on in" in t
            or "hug" in t):
        return "open"
    return None


def pick_expression(reply_text, roll, pick, now_ms, last_played_ms,
                    last_expression):
    """Pick the expression for one reply, or None for none.

    ``roll`` 0..1 is the 1/8 gate for ordinary replies (injected so
    tests are deterministic); ``pick`` 0..1 chooses which expression
    the random path lands on. Strong matches win over the roll, but
    never sooner than MIN_GAP_MS after the last expression (a pose
    takes 3.2s — a new request inside that window would collide with
    the pose still playing). The random path never repeats the last
    expression twice in a row.
    """
    if now_ms - last_played_ms < MIN_GAP_MS:
        return None
    strong = strong_match(reply_text)
    if strong is not None:
        return strong
    if roll >= RANDOM_CHANCE:
        return None
    idx = min(int(pick * len(EXPRESSIONS)), len(EXPRESSIONS) - 1)
    chosen = EXPRESSIONS[idx]
    if chosen == last_expression:
        chosen = EXPRESSIONS[(idx + 1) % len(EXPRESSIONS)]
    return chosen


# ----------------------------------------------------------------------
# Frame composition (pure PIL — no Tk, so the live proof and the
# render tests can drive it headless)
# ----------------------------------------------------------------------

def _rotate_about(img, angle_deg, center, scale_y=1.0):
    """Rotate ``img`` about ``center`` by angle_deg (y-down rotation,
    positive = visually clockwise) and stretch it vertically by
    scale_y about the same centre. Same-size result, transparent
    outside."""
    cx, cy = center
    th = math.radians(angle_deg)
    c, s = math.cos(th), math.sin(th)
    a, b = c, s
    d, e = -s / scale_y, c / scale_y
    c0 = cx - (a * cx + b * cy)
    f0 = cy - (d * cx + e * cy)
    return img.transform(img.size, Image.AFFINE, (a, b, c0, d, e, f0),
                         resample=Image.BILINEAR)


def frame_state(t_ms, pose_name=None, pose_p=0.0, speaking=False,
                motion=True, mouth_open=None, variant="new"):
    """Everything one frame needs, as plain numbers.

    ``pose_name`` is one of POSE_NAMES or "wave" (or None for rest);
    ``pose_p`` is its progress 0..1. With ``motion`` False the frame
    is pure rest — no idle sway, no breathing, no lips, no pose:
    the still avatar for a low-power machine. ``mouth_open`` (0..1)
    overrides the speaking cycle when given — a test hook so two
    frames at the same instant can be compared with the lips open
    vs closed (the face-still-while-speaking check). ``variant``
    ("new" / "signal") selects the pose table for the body shown.
    Returns a dict with, per piece, (angle_deg, target_pivot,
    scale_y) in puppet coords, plus the hand variant. The weight
    shift is FOLDED INTO the per-piece angles/pivots (each piece
    rotates by shift_rot about the feet-shifted pivot) instead of
    rotating the composited canvas afterwards: one resampling per
    piece instead of an extra whole-canvas resample, which both
    saves a large transform per frame and keeps the lips from
    bleeding onto the face through resampling. shift_rot/shift_x
    are therefore always 0.0 in the returned dict (kept as keys so
    callers can still read the raw shift from idle_shift_rot/x).
    """
    _specs, J = _geometry_for(variant)
    if not motion:
        angles_l = (0.0, 0.0, 0.0)
        angles_r = (0.0, 0.0, 0.0)
        head_tilt = 0.0
        torso_scale = 1.0
        shift_rot, shift_x = 0.0, 0.0
        mouth_open = 0.0
        active_pose = None
    else:
        torso_scale = idle_torso_breath(t_ms)
        head_tilt = idle_head_tilt(t_ms)
        shift_rot, shift_x = idle_shift_rot(t_ms), idle_shift_x(t_ms)
        angles_l = idle_arm_sway_l(t_ms)
        angles_r = idle_arm_sway_r(t_ms)
        if mouth_open is None:
            mouth_open = mouth_open01(t_ms) if speaking else 0.0
        active_pose = pose_name
        if pose_name in _poses_for(variant):
            angles_l, angles_r, extra_tilt = pose_arm_angles(pose_name,
                                                             pose_p,
                                                             variant)
            head_tilt += extra_tilt
        elif pose_name == WAVE:
            ws, we, ww, raise_env = wave_angles(pose_p, variant)
            angles_r = (ws, we, ww)     # right arm only; left keeps sway
            head_tilt += 2.0 * raise_env
    elbow_l, wrist_l = solve_arm(J["shoulder_l"], J["elbow_l0"],
                                 J["wrist_l0"],
                                 angles_l[0], angles_l[1])
    elbow_r, wrist_r = solve_arm(J["shoulder_r"], J["elbow_r0"],
                                 J["wrist_r0"],
                                 angles_r[0], angles_r[1])
    # Lips follow the head tilt: centre rotated about the neck.
    if head_tilt:
        moved = rotate_point(J["neck"], J["mouth_c0"], head_tilt)
        mouth_tr = (moved[0] - J["mouth_c0"][0],
                    moved[1] - J["mouth_c0"][1])
    else:
        mouth_tr = (0.0, 0.0)
    _mx, _my = _specs["mouth"][4], _specs["mouth"][5]
    mouth_pivot = (_mx + mouth_tr[0], _my + mouth_tr[1])
    pieces = {
        "legs": (0.0, J["feet"], 1.0),
        "torso": (0.0, J["waist"], torso_scale),
        "armUpperL": (angles_l[0], J["shoulder_l"], 1.0),
        "armForeL": (angles_l[0] + angles_l[1], elbow_l, 1.0),
        "handL": (angles_l[0] + angles_l[1] + angles_l[2], wrist_l, 1.0),
        "armUpperR": (angles_r[0], J["shoulder_r"], 1.0),
        "armForeR": (angles_r[0] + angles_r[1], elbow_r, 1.0),
        "handR": (angles_r[0] + angles_r[1] + angles_r[2], wrist_r, 1.0),
        "head": (head_tilt, J["neck"], 1.0),
        "mouth": (0.0, mouth_pivot, mouth_scale_y(mouth_open)),
    }
    # Fold the weight shift into every piece: rotating the composited
    # canvas afterwards would cost a whole extra resample per frame
    # and bleed the lips onto the face. Rotation about the feet by
    # shift_rot, then the sideways shift: each piece's angle grows by
    # shift_rot and its pivot moves to the shift-rotated position.
    if shift_rot or shift_x:
        shifted = {}
        for name, (angle, pivot, scale) in pieces.items():
            npivot = rotate_point(J["feet"], pivot, shift_rot)
            shifted[name] = (angle + shift_rot,
                             (npivot[0] + shift_x, npivot[1]), scale)
        pieces = shifted
        _sr = J["shadow_rect"]
        shadow_c = rotate_point(
            J["feet"], (_sr[0] + _sr[2] / 2.0,
                        _sr[1] + _sr[3] / 2.0), shift_rot)
        shadow_c = (shadow_c[0] + shift_x, shadow_c[1])
    else:
        _sr = J["shadow_rect"]
        shadow_c = (_sr[0] + _sr[2] / 2.0,
                    _sr[1] + _sr[3] / 2.0)
    return {"pieces": pieces, "shift_rot": 0.0, "shift_x": 0.0,
            "shadow_centre": shadow_c,
            "hand": hand_piece_for(active_pose) if active_pose else "handR",
            "mouth_open": mouth_open, "head_tilt": head_tilt}


class PuppetRenderer:
    """Composites the puppet with PIL at a display size.

    Pieces are pre-scaled once per width and cached on padded square
    frames (big enough that no rotation clips), so a frame is eleven
    small transforms + pastes — cheap enough for a 10fps idle tick
    on a weak machine (frame cost measured in DEMO_NOTES.md). No Tk
    here: :meth:`render` returns a PIL image.

    The per-piece transform uses BILINEAR resampling: BICUBIC affine
    transforms on these frames cost ~190ms each on the reference
    machine (11 pieces = 2.2s a frame — unusable for a 10fps idle
    tick), while BILINEAR is ~10x faster and the rest composite still
    matches the source well under 1%. BICUBIC also rings at sharp
    alpha edges, which bled a faint halo onto the face next to the
    moving lips; BILINEAR does not overshoot, so the lips stay glued
    to the face.
    """

    def __init__(self, assets_dir=None, width=300, variant="new"):
        if assets_dir is not None:
            self.assets_dir = Path(assets_dir)
            # An explicitly passed directory resolves to its
            # variant, so the old tests (which pass pieces/)
            # keep testing the original avatar.
            if self.assets_dir.name == "pieces":
                variant = "signal"
            elif self.assets_dir.name == "pieces_new":
                variant = "new"
        else:
            self.assets_dir = (Path(__file__).resolve().parent
                               / VARIANT_DIRS[normalize_variant(variant)])
        self.variant = normalize_variant(variant)
        self.width = int(width)
        self.scale = self.width / PUPPET_W
        self.height = int(round(PUPPET_H * self.scale))
        # Small margin so the weight-shift rotation never clips art.
        self.margin = max(6, int(round(0.02 * self.width)))
        self.img_w = self.width + 2 * self.margin
        self.img_h = self.height + 2 * self.margin
        # Cache of rotated piece frames, keyed by (piece, angle
        # quantised to 0.5 deg, scaleY quantised to 0.002). Idle sway
        # is slow, so consecutive frames re-hit the same few entries
        # and a frame is mostly pastes; poses sweep new angles and
        # miss more, which just drops frames (wall-clock progress
        # keeps the pose on schedule). FIFO-capped at 256 entries.
        self._xform_cache = {}
        self._load_pieces()

    def _load_pieces(self):
        self._frames = {}   # name -> (padded frame Image, centre px)
        for name, fn in PIECE_FILES.items():
            path = self.assets_dir / fn
            if not path.exists():
                raise FileNotFoundError("avatar piece missing: %s" % path)
            im = Image.open(path).convert("RGBA")
            w, h = im.size
            sw, sh = max(1, int(round(w * self.scale))), \
                max(1, int(round(h * self.scale)))
            if (sw, sh) != (w, h):
                im = im.resize((sw, sh), Image.LANCZOS)
            sx, sy, _, _, px, py = _geometry_for(self.variant)[0][name]
            piv = (px - sx) * self.scale, (py - sy) * self.scale
            # Padded SQUARE frame: half-side = farthest pivot-to-corner
            # distance + 2px, so no rotation ever clips the piece.
            # (Rectangular frames are NOT safe here: arms rotate up
            # to ~180 deg, and a rotated corner reaches the full
            # radial distance in any direction.)
            r_max = max(math.hypot(cx - piv[0], cy - piv[1])
                        for cx, cy in ((0, 0), (sw, 0), (0, sh), (sw, sh)))
            half = int(math.ceil(r_max)) + 2
            frame = Image.new("RGBA", (2 * half, 2 * half), (0, 0, 0, 0))
            frame.paste(im, (int(round(half - piv[0])),
                             int(round(half - piv[1]))))
            self._frames[name] = (frame, half)

    def _transformed(self, name, angle, scale_y):
        """The piece's padded frame rotated/scaled for this frame,
        from the cache when the quantised angles repeat. Angles are
        quantised to 0.5 deg and scaleY to 0.002 before transforming
        (errors <=0.25 deg / <=0.001 — invisible), so the cache key
        matches the image actually produced."""
        aq = round(angle * 2.0) / 2.0
        sq = round(scale_y / 0.002) * 0.002
        key = (name, aq, sq)
        hit = self._xform_cache.get(key)
        if hit is not None:
            return hit
        frame, half = self._frames[name]
        if aq == 0.0 and sq == 1.0:
            out = frame
        else:
            out = _rotate_about(frame, aq, (half, half), sq)
        if len(self._xform_cache) >= 256:
            self._xform_cache.pop(next(iter(self._xform_cache)))
        self._xform_cache[key] = out
        return out

    def render(self, t_ms=0, pose_name=None, pose_p=0.0, speaking=False,
               motion=True, include_shadow=True, mouth_open=None,
               variant=None):
        """Composite one frame. Returns an RGBA PIL image of size
        (img_w, img_h) on a transparent background (the Tk canvas
        behind it is Void Black). ``mouth_open`` overrides the
        speaking cycle when given (test hook — see frame_state).
        ``variant`` overrides the renderer's own variant for this
        one frame; by default the renderer uses its own."""
        state = frame_state(t_ms, pose_name, pose_p, speaking, motion,
                            mouth_open=mouth_open,
                            variant=(self.variant if variant is None
                                     else variant))
        canvas = Image.new("RGBA", (self.img_w, self.img_h),
                           (0, 0, 0, 0))
        if include_shadow:
            from PIL import ImageDraw
            # Shadow centre follows the weight shift; the ellipse
            # itself is not rotated (0.7 deg on a flat ellipse is
            # invisible — and rotating it would cost a resample).
            cx, cy = state["shadow_centre"]
            _sr = _geometry_for(self.variant)[1]["shadow_rect"]
            w, h = _sr[2], _sr[3]
            draw = ImageDraw.Draw(canvas)
            draw.ellipse([self.margin + (cx - w / 2.0) * self.scale,
                          self.margin + (cy - h / 2.0) * self.scale,
                          self.margin + (cx + w / 2.0) * self.scale,
                          self.margin + (cy + h / 2.0) * self.scale],
                         fill=(0, 0, 0, 110))
        for name in Z_ORDER:
            use = state["hand"] if name == "handR" else name
            frame, half = self._frames[use]
            angle, pivot, scale_y = state["pieces"][name]
            moved = self._transformed(use, angle, scale_y)
            tx = self.margin + pivot[0] * self.scale - half
            ty = self.margin + pivot[1] * self.scale - half
            canvas.paste(moved, (int(round(tx)), int(round(ty))), moved)
        return canvas


# ----------------------------------------------------------------------
# Tkinter panel (the API the GUI worker uses)
# ----------------------------------------------------------------------

class AvatarPanel:
    """The pieced full-body avatar for the GUI.

    Usage for the GUI worker::

        panel = AvatarPanel(parent_frame, width=300)
        panel.canvas.pack(side="right", fill="y")
        panel.set_avatar_on(True)
        panel.set_motion(True)
        panel.set_speaking(tts_is_speaking)
        panel.set_listening(handsfree_is_listening)  # pauses idle
        name = panel.request_expression_for_reply(reply_text)
        panel.set_expression("thumbs")   # direct pose, if ever needed

    With motion off the panel renders ONE still rest frame and runs
    no tick loop at all — no motion at all, by design. The avatar is
    OFF by default until the GUI turns it on.
    """

    TICK_MS = 100   # 10fps idle tick: enough for +-2deg sway, cheap

    def __init__(self, parent, width=300, assets_dir=None, variant=None):
        import tkinter as tk
        from PIL import ImageTk
        self._tk = tk
        self._ImageTk = ImageTk
        self.width = int(width)
        if variant is None:
            # No variant passed: read the stored setting. Guarded
            # (the GUI always passes it explicitly) so a missing
            # switches file still gives the default, never a crash.
            try:
                from gui import switches_info
                variant = switches_info.read_switches().get(
                    "avatar_variant")
            except Exception:
                variant = None
        self.variant = normalize_variant(variant)
        self.renderer = PuppetRenderer(assets_dir, width=width,
                                       variant=self.variant)
        self.canvas = tk.Canvas(parent, width=self.renderer.img_w,
                                height=self.renderer.img_h, bg=BG,
                                highlightthickness=0, bd=0)
        # The avatar draws on its own colour (Void Black): the
        # theme walk leaves this canvas alone, so a window colour
        # never puts a mismatched box behind the pieces. The
        # frame around it is owned by the GUI layout method
        # (Void Black while showing, tab colour while Off).
        self.canvas._theme_keep_bg = True
        self._image_id = None
        self._photo = None
        self.avatar_on = False    # starts off — the GUI turns it on
                                  # from the avatar switch (default ON)
        self.motion_on = False
        self.speaking = False
        self.listening = False
        self._pose = None         # current pose/wave name or None
        self._pose_start_ms = 0
        self._last_played_ms = 0
        self._last_expression = None
        self._ticking = False
        self._after_id = None
        self._alive = True
        self._render_frame(0)

    # -- clock ---------------------------------------------------------
    @staticmethod
    def _now_ms():
        return int(time.monotonic() * 1000)

    # -- variant ------------------------------------------------------
    def set_variant(self, variant):
        """Flip between the new body ("new") and the original
        Signal Wren body ("signal") — live, no panel rebuild: the
        renderer is swapped in place and the frame re-rendered.
        Unknown values fall back to "new". Returns the variant
        now showing."""
        self.variant = normalize_variant(variant)
        self.renderer = PuppetRenderer(width=self.width,
                                       variant=self.variant)
        if self.avatar_on:
            self._render_frame(self._now_ms())
        return self.variant

    # -- on/off --------------------------------------------------------
    def set_avatar_on(self, on):
        """Avatar on/off switch (AVATAR_SWITCH). Off = blank panel,
        no tick loop, no recomposition."""
        self.avatar_on = bool(on)
        if not self.avatar_on:
            self._stop_tick()
            self._clear()
        else:
            self._render_frame(self._now_ms())
            self._maybe_start_tick()

    def set_motion(self, on):
        """Motion switch (MOTION_SWITCH). Off = one still rest frame,
        no tick loop, no poses, no lips — no motion at all."""
        self.motion_on = bool(on)
        if not self.motion_on:
            self._pose = None
            self._stop_tick()
            if self.avatar_on:
                self._render_frame(self._now_ms())
        else:
            self._maybe_start_tick()

    def set_speaking(self, speaking):
        """True while TTS is speaking: the lips cycle. The face does
        not move — lips only. No-op while motion is off."""
        self.speaking = bool(speaking)
        if self.avatar_on and self.motion_on and not self.listening:
            self._render_frame(self._now_ms())

    def set_listening(self, listening):
        """True while listening / hands-free is active: the idle
        animation PAUSES (one static frame, no recomposition) until
        listening ends. Poses already playing finish their current
        frame but do not advance while paused."""
        self.listening = bool(listening)
        if self.listening:
            self._stop_tick()
            if self.avatar_on:
                self._render_frame(self._now_ms())
        else:
            self._maybe_start_tick()

    # -- expressions ----------------------------------------------------
    def set_expression(self, name):
        """Play one expression (pose or "wave"). Returns True if it
        started. Never starts while a pose/wave is already playing,
        while motion is off, while the avatar is off — those all
        return False. When the pose ends (or is stopped), the
        thumbs-up hand is restored by the next render, because
        ``frame_state`` only picks it while THUMBS is current."""
        if (name not in EXPRESSIONS or not self.avatar_on
                or not self.motion_on or self._pose is not None):
            return False
        self._pose = name
        self._pose_start_ms = self._now_ms()
        self._last_played_ms = self._pose_start_ms
        self._last_expression = name
        self._maybe_start_tick()
        return True

    def stop_expression(self):
        """Interrupt the current pose/wave immediately. The next
        render is rest (or idle), so the normal hand is back — the
        thumbs-up hand can never stick after an interrupt."""
        self._pose = None
        if self.avatar_on:
            self._render_frame(self._now_ms())

    def pick_for_reply(self, reply_text, now_ms=None):
        """Which expression one reply calls for, or None. Strong
        matches win; otherwise ~1/8 random, 4s gap, never the same
        twice on the random path. Does not start anything — the UI
        calls :meth:`set_expression` with the result."""
        now = self._now_ms() if now_ms is None else now_ms
        return pick_expression(reply_text, random.random(),
                               random.random(), now, self._last_played_ms,
                               self._last_expression)

    def request_expression_for_reply(self, reply_text):
        """Pick for one reply and play it. Returns the expression
        name played, or None."""
        name = self.pick_for_reply(reply_text)
        if name is not None and self.set_expression(name):
            return name
        return None

    def stop(self):
        """Stop the tick loop (call on app shutdown)."""
        self._alive = False
        self._stop_tick()

    # -- internals ------------------------------------------------------
    def _clear(self):
        if self.canvas.winfo_exists():
            self.canvas.delete("all")
        self._image_id = None
        self._photo = None

    def _show_image(self, pil_image):
        if not self.canvas.winfo_exists():
            return
        self._photo = self._ImageTk.PhotoImage(pil_image)
        if self._image_id is None:
            self._image_id = self.canvas.create_image(
                0, 0, anchor="nw", image=self._photo)
        else:
            self.canvas.itemconfig(self._image_id, image=self._photo)

    def _render_frame(self, now_ms):
        if not self.avatar_on:
            return
        pose, pose_p = None, 0.0
        if self._pose is not None:
            total = WAVE_MS if self._pose == WAVE else POSE_MS
            pose_p = (now_ms - self._pose_start_ms) / total
            if pose_p >= 1.0:
                self._pose = None
            else:
                pose = self._pose
        img = self.renderer.render(
            t_ms=now_ms, pose_name=pose, pose_p=pose_p,
            speaking=self.speaking and not self.listening,
            motion=self.motion_on)
        self._show_image(img)

    def _maybe_start_tick(self):
        if (self._alive and self.avatar_on and self.motion_on
                and not self.listening and not self._ticking):
            self._ticking = True
            self._schedule_tick()

    def _schedule_tick(self):
        try:
            self._after_id = self.canvas.after(self.TICK_MS, self._tick)
        except Exception:
            self._ticking = False

    def _tick(self):
        self._ticking = False
        self._after_id = None
        if not self._alive:
            return
        try:
            if not self.canvas.winfo_exists():
                return
        except Exception:
            return
        if self.avatar_on and self.motion_on and not self.listening:
            self._render_frame(self._now_ms())
            # Keep ticking while motion is on (idle sway), or while a
            # pose is playing out; otherwise the loop rests.
            if self._pose is not None or self.motion_on:
                self._ticking = True
                self._schedule_tick()

    def _stop_tick(self):
        self._ticking = False
        if self._after_id is not None:
            try:
                self.canvas.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
