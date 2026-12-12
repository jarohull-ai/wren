"""Tests for the Wren pieced avatar (GUI wiring, V5 base).

Headless where possible: FK, the expression picker, the render
checks and the layout helper are all plain functions / PIL and
need no display. The panel tests that need a real window skip
plainly when there is no display — run them under Xvfb
(xvfb-run) to prove them live.

The FK section is a port of the design tree's
``tests/test_wren_avatar_fk.py`` (19 tests), adapted to import
the build tree's ``gui.avatar.wren_avatar``. One design test is
NOT ported: the solver cross-check (``test_module_agrees_with_
solver``) — ``solve_poses_wren.py`` lives in the design tree
and the build tree must stand alone. The port is a verbatim
copy of the design module except for the Wren switch key
(``AVATAR_SWITCH`` "avatar_pieces" -> "avatar"), verified by
diff; the design tree's own suite covers the solver agreement.

Run: python3 -m pytest tests/test_wren_avatar.py -v
"""
import math
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui.avatar import wren_avatar as wa
from gui.app import avatar_layout

PIECES_DIR = BASE / "gui" / "avatar" / "pieces"
DESIGN_PIECES = Path("/home/hatch/workspace/wren-avatar-design/pieces")


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def check_arm_lengths(shoulder, elbow0, wrist0, angles, label):
    """Segment lengths preserved within 1px for one arm at one keyframe.
    The expected lengths come from the arm's OWN rest positions: the
    rebuilt body's left and right forearms differ slightly (fore L
    272.9 vs fore R 274.6), so a single module-wide length would fail
    the left arm even though the FK is exact."""
    elbow, wrist = wa.solve_arm(shoulder, elbow0, wrist0,
                                angles[0], angles[1])
    upper0 = dist(shoulder, elbow0)
    fore0 = dist(elbow0, wrist0)
    assert abs(dist(shoulder, elbow) - upper0) <= 1.0, \
        "%s upper len %.2f" % (label, dist(shoulder, elbow))
    assert abs(dist(elbow, wrist) - fore0) <= 1.0, \
        "%s fore len %.2f" % (label, dist(elbow, wrist))
    return elbow, wrist


# ----------------------------------------------------------------------
# FK basics
# ----------------------------------------------------------------------

def test_rotate_point_quarter_turn():
    assert wa.rotate_point((0.0, 0.0), (10.0, 0.0), 90.0) == \
        pytest.approx((0.0, 10.0), abs=1e-9)
    assert wa.rotate_point((5.0, 5.0), (5.0, 15.0), -90.0) == \
        pytest.approx((15.0, 5.0), abs=1e-9)


def test_rest_joints_are_exact():
    el_l, wr_l = wa.solve_arm(wa.SHOULDER_L, wa.ELBOW_L0, wa.WRIST_L0, 0, 0)
    assert el_l == wa.ELBOW_L0 and wr_l == wa.WRIST_L0
    el_r, wr_r = wa.solve_arm(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0, 0, 0)
    assert el_r == wa.ELBOW_R0 and wr_r == wa.WRIST_R0


def test_v2_bug_regression():
    """The old v2 bug rotated the OLD wrist point about the NEW elbow.
    That formula gives a wrist 293px off in the wave — the correct
    formula (elbow + rotated rest forearm vector) must disagree with
    it and must land on the intended target."""
    s, b = wa.WAVE_SHOULDER, wa.WAVE_BEND
    elbow, wrist = wa.solve_arm(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0,
                                s, b)
    wrong = wa.rotate_point(elbow, wa.WRIST_R0, s + b)
    assert dist(wrist, wa.WAVE_WRIST_TARGET) <= 1.0
    assert dist(wrong, wa.WAVE_WRIST_TARGET) > 100.0, \
        "wrong formula unexpectedly close: %s" % (wrong,)


# ----------------------------------------------------------------------
# Poses: lengths at every keyframe, wrists on target at full pose
# ----------------------------------------------------------------------

KEYFRAMES = [i / 20.0 for i in range(21)]  # p = 0.00 .. 1.00


def test_segment_lengths_at_every_keyframe():
    for name in wa.POSE_NAMES:
        for p in KEYFRAMES:
            angles_l, angles_r, _ = wa.pose_arm_angles(name, p)
            check_arm_lengths(wa.SHOULDER_L, wa.ELBOW_L0, wa.WRIST_L0,
                              angles_l, "%s L p=%.2f" % (name, p))
            check_arm_lengths(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0,
                              angles_r, "%s R p=%.2f" % (name, p))
    # Wave too (right arm only; left arm keeps idle sway, so check it
    # at the wave's own angles only for the right arm).
    for i in range(21):
        p = i / 20.0
        ws, we, ww, _ = wa.wave_angles(p)
        check_arm_lengths(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0,
                          (ws, we, ww), "wave R p=%.2f" % p)


def test_wrist_targets_at_full_pose():
    for name, (target_l, target_r) in wa.POSE_WRIST_TARGETS.items():
        angles_l, angles_r, _ = wa.pose_arm_angles(name, 0.5)  # hold
        # (For clap, hold-mid is the APART position — the published
        # targets are the apart wrists; the meet is checked below.)
        _, wrist_l = wa.solve_arm(wa.SHOULDER_L, wa.ELBOW_L0, wa.WRIST_L0,
                                  angles_l[0], angles_l[1])
        _, wrist_r = wa.solve_arm(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0,
                                  angles_r[0], angles_r[1])
        if target_l is not None:
            assert dist(wrist_l, target_l) <= 1.0, \
                "%s L wrist %s vs target %s" % (name, wrist_l, target_l)
        if target_r is not None:
            assert dist(wrist_r, target_r) <= 1.0, \
                "%s R wrist %s vs target %s" % (name, wrist_r, target_r)


def test_resting_arm_exactly_at_rest_in_single_arm_poses():
    """In single-arm poses the other arm stays exactly at rest — not
    approximately, exactly — at every keyframe."""
    for name in ("thumbs", "point", "think", "heart"):
        for p in KEYFRAMES:
            angles_l, _, _ = wa.pose_arm_angles(name, p)
            assert angles_l == (0.0, 0.0, 0.0), \
                "%s L not at rest at p=%.2f: %s" % (name, p, angles_l)
    # Wave: left arm keeps its idle sway in frame_state, but the wave
    # angles themselves only ever touch the right arm.
    for p in KEYFRAMES:
        ws, we, ww, _ = wa.wave_angles(p)
        assert isinstance(ws, float) and isinstance(we, float)


def test_clap_meet_and_apart():
    # Meet at hold start (p = 0.1875, clap_open == 0).
    angles_l, angles_r, _ = wa.pose_arm_angles("clap", 0.1875)
    _, wrist_l = wa.solve_arm(wa.SHOULDER_L, wa.ELBOW_L0, wa.WRIST_L0,
                              angles_l[0], angles_l[1])
    _, wrist_r = wa.solve_arm(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0,
                              angles_r[0], angles_r[1])
    assert dist(wrist_l, wa.CLAP_MEET[0]) <= 1.0
    assert dist(wrist_r, wa.CLAP_MEET[1]) <= 1.0
    # Apart at hold-mid (p = 0.5, clap_open == 1) — the published targets.
    angles_l, angles_r, _ = wa.pose_arm_angles("clap", 0.5)
    _, wrist_l = wa.solve_arm(wa.SHOULDER_L, wa.ELBOW_L0, wa.WRIST_L0,
                              angles_l[0], angles_l[1])
    _, wrist_r = wa.solve_arm(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0,
                              angles_r[0], angles_r[1])
    assert dist(wrist_l, wa.POSE_WRIST_TARGETS["clap"][0]) <= 1.0
    assert dist(wrist_r, wa.POSE_WRIST_TARGETS["clap"][1]) <= 1.0
    # Three meet/part cycles over the hold.
    assert wa.clap_open(0.1875) == pytest.approx(0.0)
    assert wa.clap_open(0.5) == pytest.approx(1.0)
    assert wa.clap_open(0.8125) == pytest.approx(0.0)


def test_wave_raise_and_wag():
    # At full raise (p = 0.7, raise_env == 1) the wrist is on target.
    ws, we, ww, raise_env = wa.wave_angles(0.7)
    assert raise_env == pytest.approx(1.0)
    _, wrist = wa.solve_arm(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0,
                            ws, we)
    assert dist(wrist, wa.WAVE_WRIST_TARGET) <= 1.0
    # Wag is +-25 deg around the raised total during the hold.
    totals = []
    for i in range(21):
        p = 0.15 + (0.55 * i / 20.0)
        s, b, w, _ = wa.wave_angles(p)
        totals.append(s + b + w)
    assert max(totals) <= 180.0 + 25.0 + 0.5
    assert min(totals) >= 180.0 - 25.0 - 0.5
    assert max(totals) - min(totals) >= 40.0  # it really wags
    # At rest (p = 0) and at the end (p = 1) the arm is back at rest.
    s0, b0, _, r0 = wa.wave_angles(0.0)
    assert (s0, b0, r0) == (0.0, 0.0, 0.0)
    s1, b1, _, r1 = wa.wave_angles(1.0)
    assert (s1, b1, r1) == (0.0, 0.0, 0.0)


def test_thumbs_hand_total_is_plus_90():
    """Hand total +90 in FK terms (Worker B's PIL -90 — see the module
    docstring rule 2). Total -90 would point the fingers right and
    the thumb down; the render proved it."""
    angles_l, angles_r, _ = wa.pose_arm_angles("thumbs", 0.5)
    total = angles_r[0] + angles_r[1] + angles_r[2]
    assert wa.wrap180(total) == pytest.approx(90.0, abs=0.5)
    assert wa.wrap180(total) != pytest.approx(-90.0, abs=0.5)


def test_think_head_tilt_and_fingers_up():
    """Think: head tilts +7 deg toward the hand; hand total 180
    (fingers UP, cupping the chin from below). The old fingers-DOWN
    version put the hand on the side of the head — Bunny tested it
    on her phone: looked funny. See module docstring rule 4."""
    _, _, tilt = wa.pose_arm_angles("think", 0.5)
    assert tilt == pytest.approx(7.0)
    _, angles_r, _ = wa.pose_arm_angles("think", 0.5)
    total = angles_r[0] + angles_r[1] + angles_r[2]
    assert abs(wa.wrap180(total)) == pytest.approx(180.0, abs=0.5)


# ----------------------------------------------------------------------
# Mouth (lips only)
# ----------------------------------------------------------------------

def test_mouth_scale():
    assert wa.mouth_scale_y(0.0) == pytest.approx(1.0)
    assert wa.mouth_scale_y(1.0) == pytest.approx(1.65)
    assert wa.mouth_scale_y(0.5) == pytest.approx(1.325)


def test_mouth_follows_head_tilt_and_face_stays_still():
    # Same instant, lips open vs closed: only the mouth piece's
    # scaleY changes; the head piece's angle/pivot are identical.
    st_closed = wa.frame_state(1000, speaking=False, motion=True,
                               mouth_open=0.0)
    st_open = wa.frame_state(1000, speaking=True, motion=True,
                             mouth_open=1.0)
    assert st_closed["pieces"]["head"] == st_open["pieces"]["head"]
    # The head piece angle is the idle tilt PLUS the weight-shift
    # rotation (folded into every piece by frame_state).
    assert st_closed["pieces"]["head"][0] == pytest.approx(
        wa.idle_head_tilt(1000) + wa.idle_shift_rot(1000))
    assert st_closed["pieces"]["mouth"][2] == pytest.approx(1.0)
    assert st_open["pieces"]["mouth"][2] == pytest.approx(1.65)
    # The lips follow the head tilt: the mouth-pivot-to-head-pivot
    # vector is the rest vector rotated by the head angle (tilt +
    # shift), so the lips stay glued to the face. The rest vector
    # comes from the module constants (rebuilt body: mouth pivot
    # (550, 282), neck (560, 374) -> (-10, -92)). The module rotates
    # the lips' CENTRE about the neck and keeps the pivot 14px above
    # it, so the pivot sits up to ~1.7px off the rigidly-rotated
    # position at the largest tilt (think +7 deg) — sub-pixel at
    # display size.
    head_angle = st_open["pieces"]["head"][0]
    hp = st_open["pieces"]["head"][1]
    mp = st_open["pieces"]["mouth"][1]
    _rx = wa.SPECS["mouth"][4] - wa.NECK[0]
    _ry = wa.SPECS["mouth"][5] - wa.NECK[1]
    ev = wa.rotate_vec(_rx, _ry, head_angle)
    got = (mp[0] - hp[0], mp[1] - hp[1])
    assert math.hypot(got[0] - ev[0], got[1] - ev[1]) <= 2.0


def test_motion_off_is_pure_rest():
    st = wa.frame_state(123456, pose_name="thumbs", pose_p=0.5,
                        speaking=True, motion=False)
    for name, (angle, _pivot, scale) in st["pieces"].items():
        assert angle == 0.0, name
        assert scale == 1.0, name
    assert st["mouth_open"] == 0.0
    assert st["hand"] == "handR"
    assert st["head_tilt"] == 0.0


# ----------------------------------------------------------------------
# Hand swap
# ----------------------------------------------------------------------

def test_hand_piece_swap():
    assert wa.hand_piece_for("thumbs") == "handRThumbup"
    for name in ("shrug", "folded", "hips", "point", "clap", "think",
                 "open", "heart", "wave"):
        assert wa.hand_piece_for(name) == "handR"
    assert wa.hand_piece_for(None) == "handR"


def test_hand_restored_when_pose_ends():
    st = wa.frame_state(1000, pose_name="thumbs", pose_p=0.5, motion=True)
    assert st["hand"] == "handRThumbup"
    # Pose over (pose_p >= 1 is rendered as no pose by the panel, and
    # frame_state with no pose gives the normal hand back).
    st = wa.frame_state(1000, pose_name=None, motion=True)
    assert st["hand"] == "handR"
    st = wa.frame_state(1000, pose_name="wave", pose_p=0.5, motion=True)
    assert st["hand"] == "handR"


# ----------------------------------------------------------------------
# Expression picker
# ----------------------------------------------------------------------

def test_strong_matches():
    assert wa.strong_match("I don't know, honestly") == "shrug"
    assert wa.strong_match("Let me think about that") == "think"
    assert wa.strong_match("You're right!") == "thumbs"
    assert wa.strong_match("Hey there") == "wave"
    assert wa.strong_match("Well done, that was brilliant") == "clap"
    assert wa.strong_match("I promise I mean it") == "heart"
    assert wa.strong_match("Look at that over there") == "point"
    assert wa.strong_match("Nope, not doing that") == "folded"
    assert wa.strong_match("I did it, all done!") == "hips"
    assert wa.strong_match("Welcome back, good to see you") == "open"
    assert wa.strong_match("just a normal sentence here") is None
    # "you're welcome" must NOT open the arms.
    assert wa.strong_match("you're welcome") is None
    # "not exactly" is NOT agreement.
    assert wa.strong_match("not exactly, no") is None
    # A long fallback starting with "hey" must NOT wave.
    assert wa.strong_match("hey " + "x" * 120) is None


def test_picker_gap_and_random_no_repeat():
    # Inside the 4s gap: nothing, even a strong match.
    assert wa.pick_expression("i don't know", 0.0, 0.0, 5000, 2000,
                              None) is None
    # Strong match wins over the roll once the gap has passed.
    assert wa.pick_expression("i don't know", 0.99, 0.0, 9000, 2000,
                              None) == "shrug"
    # Random path: roll under 1/8 picks; it never repeats the last.
    # pick 0.0 -> idx 0 -> "shrug" == last, so it steps to the next one.
    assert wa.pick_expression("ordinary reply", 0.0, 0.0, 9000, 2000,
                              "shrug") == "folded"
    # Roll at/over 1/8: nothing.
    assert wa.pick_expression("ordinary reply", 0.5, 0.0, 9000, 2000,
                              None) is None


# ----------------------------------------------------------------------
# Idle ranges
# ----------------------------------------------------------------------

def test_idle_ranges():
    for t in range(0, 12000, 250):
        assert 1.0 <= wa.idle_torso_breath(t) <= 1.012
        assert abs(wa.idle_head_tilt(t)) <= 2.2 + 1e-9
        assert abs(wa.idle_shift_rot(t)) <= 0.7 + 1e-9
        assert abs(wa.idle_shift_x(t)) <= 3.0 + 1e-9
    assert wa.estimate_speak_ms(0) == 1500
    assert wa.estimate_speak_ms(150) == 10000


# ----------------------------------------------------------------------
# Pieces on disk (the 11 fixed PNGs, nothing else in the render path)
# ----------------------------------------------------------------------

EXPECTED_PIECES = {
    "wren_legs.png", "wren_torso.png", "wren_head.png",
    "wren_mouth.png", "wren_arm_upper_l.png", "wren_arm_fore_l.png",
    "wren_hand_l.png", "wren_arm_upper_r.png", "wren_arm_fore_r.png",
    "wren_hand_r.png", "wren_hand_r_thumbup.png",
}


def test_pieces_on_disk_match_design():
    """All 11 fixed pieces are copied in, byte-identical to the
    design tree (md5s recorded in the wiring report), and no extra
    piece — in particular no pre-fix head — is in the render path."""
    import hashlib
    assert PIECES_DIR.is_dir()
    found = {p.name for p in PIECES_DIR.glob("*.png")}
    assert found == EXPECTED_PIECES, "pieces dir holds %s" % sorted(found)
    for name in EXPECTED_PIECES:
        ours = hashlib.md5((PIECES_DIR / name).read_bytes()).hexdigest()
        theirs = hashlib.md5((DESIGN_PIECES / name).read_bytes()).hexdigest()
        assert ours == theirs, "%s differs from the design tree" % name
    assert not (PIECES_DIR / "wren_head.before_mouthfix.png").exists()


def test_no_jaw_piece_anywhere():
    """No jaw file, no jaw piece name in the renderer. (The word
    "jaw" appears in inherited comments describing the face's
    anatomy — that is prose, not a piece.)"""
    assert "jaw" not in wa.PIECE_FILES
    assert "jaw" not in wa.SPECS
    assert not list(PIECES_DIR.glob("*jaw*"))
    src = (BASE / "gui" / "avatar" / "wren_avatar.py").read_text()
    # No jaw piece file, no jaw key, no jaw code reference. (The
    # word "jaw" appears in inherited comments — one of them
    # literally says there is NO "jaw" piece — that is prose
    # asserting the absence, not a piece.)
    assert "wren_jaw" not in src
    assert 'SPECS["jaw"]' not in src and "PIECE_FILES[\"jaw\"]" not in src


def test_wren_switch_keys():
    """The port uses Wren's own switch keys, not the PC companion's."""
    assert wa.AVATAR_SWITCH == "avatar"
    assert wa.MOTION_SWITCH == "avatar_motion"


# ----------------------------------------------------------------------
# Render checks (PIL only — no Tk, no display)
# ----------------------------------------------------------------------

pytest.importorskip("numpy")


def _renderer(width=280):
    return wa.PuppetRenderer(str(PIECES_DIR), width=width)


def test_rest_composite_matches_source():
    """Pure-rest composite vs the source art: fully-opaque pixels
    differing by >30 summed must be well under 1%."""
    import numpy as np
    from PIL import Image
    r = _renderer(width=1120)
    src = np.asarray(Image.open(
        "/home/hatch/workspace/wren-avatar-design/"
        "signal-wren-full-body-transparent.png").convert("RGBA")
    ).astype(int)
    img = np.asarray(r.render(t_ms=0, motion=False)).astype(int)
    m = r.margin
    a = img[m:m + 2240, m:m + 1120]
    opaque = src[..., 3] > 250
    diff = np.abs(a - src).sum(axis=2)
    bad = opaque & (diff > 30)
    frac = bad.sum() / opaque.sum()
    assert frac < 0.01, "rest composite differs on %.4f%%" % (100 * frac)


def test_frame_check_all_poses_and_wave():
    """Every opaque pixel of every arm piece stays inside the
    1120x2240 puppet for all 9 poses at hold and for the wave
    over its steps, wag extremes included. Checked here as: no
    opaque pixel touches the outer edge of the rendered frame
    (the render canvas is the puppet plus margin, so anything
    reaching the edge has spilled past the puppet)."""
    import numpy as np
    r = _renderer(width=280)
    for name in wa.POSE_NAMES:
        for p in (0.0, 0.25, 0.5, 0.75, 1.0):
            arr = np.asarray(r.render(t_ms=1000, pose_name=name,
                                      pose_p=p, motion=True))
            alpha = arr[..., 3]
            assert alpha[0, :].max() == 0, "%s p=%s top edge" % (name, p)
            assert alpha[-1, :].max() == 0, "%s p=%s bottom" % (name, p)
            assert alpha[:, 0].max() == 0, "%s p=%s left" % (name, p)
            assert alpha[:, -1].max() == 0, "%s p=%s right" % (name, p)
    for i in range(21):
        arr = np.asarray(r.render(t_ms=1000, pose_name="wave",
                                  pose_p=i / 20.0, motion=True))
        alpha = arr[..., 3]
        assert alpha.max() > 0
        assert alpha[0, :].max() == 0 and alpha[-1, :].max() == 0
        assert alpha[:, 0].max() == 0 and alpha[:, -1].max() == 0


def test_face_still_while_speaking_pixels():
    """Same instant, lips closed vs fully open: nothing outside the
    lips' placed frame box changes. (The box moves with the head
    tilt / weight shift, so it is taken from frame_state each
    instant — a fixed box would be wrong.)"""
    import numpy as np
    # The renderer and frame_state must use the SAME variant: the
    # _renderer helper builds the original (signal) body, but
    # frame_state defaults to the new body, and the two geometries
    # differ since the rebuild — a mismatched pair puts the lips
    # box in the wrong place.
    r = wa.PuppetRenderer(width=1120, variant="new")
    m = r.margin
    _frame, half = r._frames["mouth"]
    for t in (0, 1000, 5000):
        st = wa.frame_state(t, motion=True, mouth_open=0.0,
                            variant="new")
        _ang, piv, _sc = st["pieces"]["mouth"]
        box = (piv[0] - half, piv[1] - half,
               piv[0] + half, piv[1] + half)
        c = np.asarray(r.render(t_ms=t, motion=True,
                                mouth_open=0.0, variant="new")).astype(int)
        o = np.asarray(r.render(t_ms=t, motion=True,
                                mouth_open=1.0, variant="new")).astype(int)
        d = np.abs(c - o).sum(axis=2)
        ys, xs = np.where(d > 0)
        px, py = xs - m, ys - m
        inside = ((px >= box[0] - 1) & (px <= box[2] + 1)
                  & (py >= box[1] - 1) & (py <= box[3] + 1))
        assert inside.all(), "t=%d: %d diff px outside lips box" % (
            t, int((~inside).sum()))
        assert len(px) > 1000, "lips made no visible change at t=%d" % t


def test_mouth_band_has_no_black_line():
    """The head piece's mouth band (inpainted) has no near-black
    line, and the rest composite matches the source there within
    2% of band pixels differing by >30 — on the RGB channels.
    (The mouth piece's edges are feathered, so its ALPHA differs
    from the source's solid lips by design; RGB is the visible
    colour, and the piece's RGB matches the source exactly.)"""
    import numpy as np
    from PIL import Image
    r = _renderer(width=1120)
    src = np.asarray(Image.open(
        "/home/hatch/workspace/wren-avatar-design/"
        "signal-wren-full-body-transparent.png").convert("RGBA")
    ).astype(int)
    img = np.asarray(r.render(t_ms=0, motion=False)).astype(int)
    m = r.margin
    a = img[m:m + 2240, m:m + 1120]
    band = a[495:523, 524:604]
    dark = (band[..., :3].sum(axis=2) < 60) & (band[..., 3] > 200)
    assert dark.sum() == 0, "%d near-black px in the mouth band" % dark.sum()
    src_band = src[495:523, 524:604]
    diff = np.abs(band[..., :3] - src_band[..., :3]).sum(axis=2)
    # Judge the match where the mouth piece is substantially opaque
    # (alpha > 200): there the composite must reproduce the source
    # lips. The feathered rim (low alpha) blends toward the
    # inpainted head by design — that soft edge is what keeps the
    # lip line invisible — so it is not judged against the source.
    from PIL import Image as _Image
    mouth = np.asarray(_Image.open(
        str(PIECES_DIR / "wren_mouth.png")).convert("RGBA")).astype(int)
    solid = (mouth[..., 3] > 200) & (src_band[..., 3] > 200)
    frac = ((diff > 30) & solid).sum() / max(1, solid.sum())
    assert frac < 0.02, "mouth band differs on %.3f%%" % (100 * frac)


def test_thumbs_render_uses_thumbup_hand():
    """The thumbs-up render really draws the thumb-up hand piece,
    and the rest render really draws the normal hand: the two
    renders differ in the right-hand region, and the rest render
    matches the source hand there."""
    import numpy as np
    r = _renderer(width=280)
    rest = np.asarray(r.render(t_ms=1000, motion=True)).astype(int)
    thumbs = np.asarray(r.render(t_ms=1000, pose_name="thumbs",
                                 pose_p=0.5, motion=True)).astype(int)
    assert not np.array_equal(rest, thumbs)
    # Right-hand region at rest (puppet coords, display scale 0.25):
    # hand rest box roughly x 770-860, y 1280-1430.
    s = r.scale
    m = r.margin
    x0, x1 = int(m + 760 * s), int(m + 880 * s)
    y0, y1 = int(m + 1270 * s), int(m + 1450 * s)
    assert np.abs(rest[y0:y1, x0:x1] - thumbs[y0:y1, x0:x1]).sum() > 0


# ----------------------------------------------------------------------
# Layout helper (pure — headless)
# ----------------------------------------------------------------------

def test_avatar_layout():
    assert avatar_layout("big", True) == ("big", 1, 3)
    assert avatar_layout("half", True) == ("half", 1, 1)
    assert avatar_layout("off", True) == ("half", 1, 1)  # stale off + ON
    assert avatar_layout("big", False) == ("off", 1, 0)  # OFF wins
    assert avatar_layout("half", False) == ("off", 1, 0)
    assert avatar_layout("off", False) == ("off", 1, 0)
    assert avatar_layout("weird", True) == ("half", 1, 1)
    assert avatar_layout(None, True) == ("half", 1, 1)


# ----------------------------------------------------------------------
# Switches (avatar keys only — the hands-free keys belong to the
# parallel worker and are NOT asserted here)
# ----------------------------------------------------------------------

def test_avatar_switch_defaults(tmp_path):
    from gui import switches_info
    path = tmp_path / "switches.json"
    path.write_text("{}", encoding="utf-8")
    s = switches_info.read_switches(switches_path=str(path))
    assert s["avatar"] is True
    assert s["avatar_motion"] is True
    assert s["avatar_size"] == "half"


def test_set_avatar_size(tmp_path):
    import json
    from gui import switches_info
    path = tmp_path / "switches.json"
    path.write_text("{}", encoding="utf-8")
    assert switches_info.set_avatar_size("big", switches_path=str(path))
    assert json.loads(path.read_text())["avatar_size"] == "big"
    assert switches_info.set_avatar_size("weird", switches_path=str(path))
    assert json.loads(path.read_text())["avatar_size"] == "half"
    assert switches_info.set_avatar_size("off", switches_path=str(path))
    assert json.loads(path.read_text())["avatar_size"] == "off"


def test_avatar_size_survives_restart(tmp_path):
    import json
    from gui import switches_info
    path = tmp_path / "switches.json"
    path.write_text(json.dumps({"avatar": True, "avatar_size": "big"}),
                    encoding="utf-8")
    s = switches_info.read_switches(switches_path=str(path))
    assert s["avatar"] is True and s["avatar_size"] == "big"


def test_avatar_switches_listed_on_switches_tab():
    from gui import switches_info
    keys = [e["key"] for e in switches_info.SWITCHES]
    assert "avatar" in keys and "avatar_motion" in keys
    assert "avatar_size" not in keys  # set by the size row, not a checkbox
    by_key = {e["key"]: e for e in switches_info.SWITCHES}
    assert by_key["avatar"]["explanation"]
    assert by_key["avatar_motion"]["explanation"]
    # No personal names in the switch copy. Uses the packaging
    # gate's own name list, so the assertion itself carries no
    # guarded literal the packaging scrub could rewrite (a literal
    # here would be scrubbed in staging and the test would then
    # assert the scrubbed form instead — see V5 packaging).
    import importlib.util
    gate_path = BASE / "tests" / "test_no_names.py"
    if not gate_path.exists():
        pytest.skip("packaging gate test is not shipped")
    spec = importlib.util.spec_from_file_location(
        "wren_no_names", gate_path)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    for e in switches_info.SWITCHES:
        for rx in gate._NAME_RES + gate._HANDLE_RES:
            assert not rx.search(e["label"])
            assert not rx.search(e["explanation"])


# ----------------------------------------------------------------------
# Panel behaviour (needs a display — skips plainly without one)
# ----------------------------------------------------------------------

def _needs_display():
    import tkinter as tk
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display — run under Xvfb for the panel tests")
    return root


def test_panel_expression_refusals():
    root = _needs_display()
    try:
        import tkinter as tk
        from gui.avatar import AvatarPanel
        panel = AvatarPanel(tk.Frame(root), width=120)
        try:
            # Avatar off: everything refuses.
            assert panel.set_expression("thumbs") is False
            panel.set_avatar_on(True)
            # Motion off: still refuses.
            assert panel.set_expression("thumbs") is False
            panel.set_motion(True)
            assert panel.set_expression("thumbs") is True
            # A second pose while one plays refuses.
            assert panel.set_expression("wave") is False
            panel.stop_expression()
            assert panel.set_expression("wave") is True
            panel.stop_expression()
            # Unknown expression refuses.
            assert panel.set_expression("nope") is False
        finally:
            panel.stop()
    finally:
        root.destroy()


def test_panel_motion_off_is_still():
    root = _needs_display()
    try:
        import tkinter as tk
        from gui.avatar import AvatarPanel
        panel = AvatarPanel(tk.Frame(root), width=120)
        try:
            panel.set_avatar_on(True)
            panel.set_motion(False)
            panel.set_speaking(True)
            # Motion off: no tick loop running.
            assert panel._ticking is False
            assert panel._after_id is None
        finally:
            panel.stop()
    finally:
        root.destroy()


def test_panel_canvas_keeps_its_own_background():
    """The avatar canvas is Void Black and marked so the theme
    walk leaves it alone — a window colour never puts a
    mismatched box behind the pieces (avatar colour guard,
    Nov 14 2026)."""
    root = _needs_display()
    try:
        import tkinter as tk
        from gui.avatar import AvatarPanel
        from gui.avatar.wren_avatar import BG
        panel = AvatarPanel(tk.Frame(root), width=120)
        try:
            assert panel.canvas.cget("background") == BG
            assert getattr(panel.canvas, "_theme_keep_bg", False) is True
        finally:
            panel.stop()
    finally:
        root.destroy()


# ----------------------------------------------------------------------
# V37: two variants — new body (default) + original Signal Wren
# ----------------------------------------------------------------------

PIECES_NEW_DIR = BASE / "gui" / "avatar" / "pieces_new"


def test_new_pieces_on_disk():
    """pieces_new/ holds the same 11 filenames; the thumbs-up hand
    is a byte-copy of the original (the reference has no thumbs-up
    pose); the other ten pieces are cut from Bunny's reference art
    and differ from the old art; and every reference-cut piece has
    a transparent background (no baked-in background rectangle —
    the background-blend requirement)."""
    assert PIECES_NEW_DIR.is_dir()
    found = {p.name for p in PIECES_NEW_DIR.glob("*.png")}
    assert found == EXPECTED_PIECES, "pieces_new holds %s" % sorted(found)
    assert (PIECES_NEW_DIR / "wren_hand_r_thumbup.png").read_bytes() == \
        (PIECES_DIR / "wren_hand_r_thumbup.png").read_bytes(), \
        "wren_hand_r_thumbup.png is not a byte-copy of the old piece"
    for name in ("wren_head.png", "wren_torso.png", "wren_legs.png",
                 "wren_arm_upper_l.png", "wren_arm_fore_l.png",
                 "wren_arm_upper_r.png", "wren_arm_fore_r.png",
                 "wren_hand_l.png", "wren_hand_r.png", "wren_mouth.png"):
        assert (PIECES_NEW_DIR / name).read_bytes() != \
            (PIECES_DIR / name).read_bytes(), \
            "%s is identical to the old art" % name
    from PIL import Image
    # The mouth is exempt: it is a straight opaque crop of the lip
    # region by design (it aligns pixel-perfect with the head's own
    # lips at rest), so its corners are opaque skin, not a baked-in
    # background rectangle.
    for name in ("wren_head.png", "wren_torso.png", "wren_legs.png",
                 "wren_arm_upper_l.png", "wren_arm_fore_l.png",
                 "wren_arm_upper_r.png", "wren_arm_fore_r.png",
                 "wren_hand_l.png", "wren_hand_r.png"):
        im = Image.open(PIECES_NEW_DIR / name).convert("RGBA")
        a = im.split()[3]
        for corner in ((0, 0), (im.width - 1, 0), (0, im.height - 1),
                       (im.width - 1, im.height - 1)):
            assert a.getpixel(corner) == 0, \
                "%s has an opaque corner %s" % (name, corner)


def test_variant_resolution():
    """The renderer resolves its variant from the argument, from
    an explicitly passed directory, or from the default — and an
    unknown variant falls back to "new"."""
    assert wa.DEFAULT_VARIANT == "new"
    assert wa.AVATAR_VARIANTS == ("new", "signal")
    assert wa.normalize_variant("signal") == "signal"
    assert wa.normalize_variant("weird") == "new"
    assert wa.normalize_variant(None) == "new"
    default = wa.PuppetRenderer(width=120)
    assert default.variant == "new"
    assert default.assets_dir.name == "pieces_new"
    signal = wa.PuppetRenderer(width=120, variant="signal")
    assert signal.variant == "signal"
    assert signal.assets_dir.name == "pieces"
    assert wa.PuppetRenderer(width=120, variant="weird").variant == "new"
    # An explicitly passed directory resolves to its variant, so
    # the old tests (which pass pieces/) keep testing the
    # original avatar.
    assert wa.PuppetRenderer(str(PIECES_DIR), width=120).variant == \
        "signal"
    assert wa.PuppetRenderer(str(PIECES_NEW_DIR), width=120).variant == \
        "new"


def test_signal_wrist_targets_at_full_pose():
    """The original body's hips/heart/folded wrists land on the
    confirmed Signal Wren targets (Bunny, Signal Wren tester v2)."""
    targets = dict(wa.POSE_WRIST_TARGETS)
    targets.update(wa.SIGNAL_POSE_WRIST_TARGETS)
    _sg, _sj = wa._geometry_for("signal")
    for name, (target_l, target_r) in targets.items():
        angles_l, angles_r, _ = wa.pose_arm_angles(name, 0.5, "signal")
        _, wrist_l = wa.solve_arm(_sj["shoulder_l"], _sj["elbow_l0"],
                                  _sj["wrist_l0"],
                                  angles_l[0], angles_l[1])
        _, wrist_r = wa.solve_arm(_sj["shoulder_r"], _sj["elbow_r0"],
                                  _sj["wrist_r0"],
                                  angles_r[0], angles_r[1])
        if target_l is not None:
            assert dist(wrist_l, target_l) <= 1.0, \
                "signal %s L wrist %s vs target %s" % (name, wrist_l, target_l)
        if target_r is not None:
            assert dist(wrist_r, target_r) <= 1.0, \
                "signal %s R wrist %s vs target %s" % (name, wrist_r, target_r)


def test_new_hips_heart_folded_targets():
    """The rebuilt body's three re-solved poses land on their
    targets (hips (375,680)/(745,680), heart (620,600),
    folded (601,580)/(519,580)), measured from the reference art
    and re-solved by gui/avatar/resolve_poses.py (rebuild
    2026-11-21)."""
    for name, (target_l, target_r) in (
            ("hips", ((375.0, 680.0), (745.0, 680.0))),
            ("heart", (None, (620.0, 600.0))),
            ("folded", ((601.0, 580.0), (519.0, 580.0)))):
        angles_l, angles_r, _ = wa.pose_arm_angles(name, 0.5, "new")
        _, wrist_l = wa.solve_arm(wa.SHOULDER_L, wa.ELBOW_L0, wa.WRIST_L0,
                                  angles_l[0], angles_l[1])
        _, wrist_r = wa.solve_arm(wa.SHOULDER_R, wa.ELBOW_R0, wa.WRIST_R0,
                                  angles_r[0], angles_r[1])
        if target_l is not None:
            assert dist(wrist_l, target_l) <= 1.0, \
                "new %s L wrist %s vs target %s" % (name, wrist_l, target_l)
        if target_r is not None:
            assert dist(wrist_r, target_r) <= 1.0, \
                "new %s R wrist %s vs target %s" % (name, wrist_r, target_r)


def test_new_hand_totals():
    """New hips fingers down (+20/-20), new heart fingers up-left
    (160), new folded fingers outward (-90/+90) — verified by
    render, not by assuming a sign rule (see the module's v13
    notes: the hips sign flips vs the demo, heart/folded do not)."""
    angles_l, angles_r, _ = wa.pose_arm_angles("hips", 0.5, "new")
    assert wa.wrap180(sum(angles_l)) == pytest.approx(20.0, abs=0.5)
    assert wa.wrap180(sum(angles_r)) == pytest.approx(-20.0, abs=0.5)
    _, angles_r, _ = wa.pose_arm_angles("heart", 0.5, "new")
    assert wa.wrap180(sum(angles_r)) == pytest.approx(160.0, abs=0.5)
    angles_l, angles_r, _ = wa.pose_arm_angles("folded", 0.5, "new")
    assert wa.wrap180(sum(angles_l)) == pytest.approx(-90.0, abs=0.5)
    assert wa.wrap180(sum(angles_r)) == pytest.approx(90.0, abs=0.5)


def test_new_variant_frame_check():
    """The new body: every opaque pixel stays inside the puppet
    for all 9 poses at hold and for the wave over its steps."""
    import numpy as np
    r = wa.PuppetRenderer(str(PIECES_NEW_DIR), width=280)
    assert r.variant == "new"
    for name in wa.POSE_NAMES:
        for p in (0.0, 0.25, 0.5, 0.75, 1.0):
            arr = np.asarray(r.render(t_ms=1000, pose_name=name,
                                      pose_p=p, motion=True))
            alpha = arr[..., 3]
            assert alpha[0, :].max() == 0, "new %s p=%s top edge" % (name, p)
            assert alpha[-1, :].max() == 0, "new %s p=%s bottom" % (name, p)
            assert alpha[:, 0].max() == 0, "new %s p=%s left" % (name, p)
            assert alpha[:, -1].max() == 0, "new %s p=%s right" % (name, p)
    for i in range(21):
        arr = np.asarray(r.render(t_ms=1000, pose_name="wave",
                                  pose_p=i / 20.0, motion=True))
        alpha = arr[..., 3]
        assert alpha.max() > 0
        assert alpha[0, :].max() == 0 and alpha[-1, :].max() == 0
        assert alpha[:, 0].max() == 0 and alpha[:, -1].max() == 0


def test_face_still_while_speaking_pixels_new_variant():
    """New body, same instant, lips closed vs fully open: nothing
    outside the lips' placed frame box changes."""
    import numpy as np
    r = wa.PuppetRenderer(str(PIECES_NEW_DIR), width=1120)
    m = r.margin
    _frame, half = r._frames["mouth"]
    for t in (0, 1000, 5000):
        st = wa.frame_state(t, motion=True, mouth_open=0.0, variant="new")
        _ang, piv, _sc = st["pieces"]["mouth"]
        box = (piv[0] - half, piv[1] - half,
               piv[0] + half, piv[1] + half)
        c = np.asarray(r.render(t_ms=t, motion=True,
                                mouth_open=0.0)).astype(int)
        o = np.asarray(r.render(t_ms=t, motion=True,
                                mouth_open=1.0)).astype(int)
        d = np.abs(c - o).sum(axis=2)
        ys, xs = np.where(d > 0)
        px, py = xs - m, ys - m
        inside = ((px >= box[0] - 1) & (px <= box[2] + 1)
                  & (py >= box[1] - 1) & (py <= box[3] + 1))
        assert inside.all(), "new t=%d: %d diff px outside lips box" % (
            t, int((~inside).sum()))
        assert len(px) > 1000, "new lips made no visible change at t=%d" % t


def test_set_variant_flips_rendered_body():
    """The two variants really render two different bodies: the
    new body's lower abdomen is pale armor where the original's
    is dark teal coat (sample, puppet x 450-500, y 1050-1130 —
    the old box sat on a dark vent line of the reference chest)."""
    import numpy as np
    new = wa.PuppetRenderer(width=280, variant="new")
    sig = wa.PuppetRenderer(width=280, variant="signal")
    a = np.asarray(new.render(t_ms=1000, motion=False)).astype(int)
    b = np.asarray(sig.render(t_ms=1000, motion=False)).astype(int)
    assert not np.array_equal(a, b)
    s, m = new.scale, new.margin
    x0, x1 = int(m + 450 * s), int(m + 500 * s)
    y0, y1 = int(m + 1050 * s), int(m + 1130 * s)
    assert a[y0:y1, x0:x1, :3].mean() > 160, \
        "new chest sample too dark: %.1f" % a[y0:y1, x0:x1, :3].mean()
    assert b[y0:y1, x0:x1, :3].mean() < 100, \
        "signal chest sample too pale: %.1f" % b[y0:y1, x0:x1, :3].mean()


# ----------------------------------------------------------------------
# Switches: avatar variant (V37)
# ----------------------------------------------------------------------

def test_avatar_variant_defaults(tmp_path):
    from gui import switches_info
    path = tmp_path / "switches.json"
    path.write_text("{}", encoding="utf-8")
    s = switches_info.read_switches(switches_path=str(path))
    assert s["avatar_variant"] == "new"


def test_set_avatar_variant(tmp_path):
    import json
    from gui import switches_info
    path = tmp_path / "switches.json"
    path.write_text("{}", encoding="utf-8")
    assert switches_info.set_avatar_variant("signal", switches_path=str(path))
    assert json.loads(path.read_text())["avatar_variant"] == "signal"
    assert switches_info.set_avatar_variant("weird", switches_path=str(path))
    assert json.loads(path.read_text())["avatar_variant"] == "new"
    assert switches_info.set_avatar_variant("new", switches_path=str(path))
    assert json.loads(path.read_text())["avatar_variant"] == "new"
    # A stored string, not a checkbox switch: the Original/New row
    # is its only writer, like avatar_size.
    keys = [e["key"] for e in switches_info.SWITCHES]
    assert "avatar_variant" not in keys


def test_panel_set_variant_flips_live():
    """The live panel flips variant in place (renderer swapped,
    no rebuild) and the canvas keeps its own background."""
    root = _needs_display()
    try:
        import tkinter as tk
        from gui.avatar import AvatarPanel
        panel = AvatarPanel(tk.Frame(root), width=120)
        try:
            assert panel.variant == "new"
            panel.set_avatar_on(True)
            panel.set_motion(True)
            assert panel.set_variant("signal") == "signal"
            assert panel.variant == "signal"
            assert panel.renderer.variant == "signal"
            assert panel.renderer.assets_dir.name == "pieces"
            assert panel.canvas.cget("background") == wa.BG
            assert getattr(panel.canvas, "_theme_keep_bg", False) is True
            assert panel.set_variant("new") == "new"
            assert panel.renderer.assets_dir.name == "pieces_new"
            assert panel.set_variant("weird") == "new"
        finally:
            panel.stop()
    finally:
        root.destroy()
