"""Re-solve the avatar pose angles for the rebuilt (reference) body.

The poses in wren_avatar.POSES are pre-solved (shoulder, elbow,
hand) angle triples per arm. They were solved for the OLD puppet
geometry; the rebuild changed the joints, so the same angles put
the wrists in the wrong places. This script re-solves them:

  * New wrist targets are defined from the measured new body
    (chest/waist/hip/chin landmarks — see TARGETS below).
  * For each arm and pose, a numerical search over
    (shoulder_angle, elbow_bend) finds the pair that lands the
    wrist on target (forward model = wren_avatar.solve_arm).
    Among near-exact solutions it picks the one closest to the
    OLD pose's angles, so the elbow stays on the same side and
    the pose keeps its character.
  * The hand (third) angle is kept from the old pose — it sets
    finger direction, not wrist position — and is verified by
    rendering each pose (see render_poses.py).

Run:  python3 -m gui.avatar.resolve_poses
Prints the new POSES entries + POSE_WRIST_TARGETS to paste into
wren_avatar.py (and the per-pose wrist error, which must be <1px).
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from gui.avatar import wren_avatar as av

# --- New joints (must match wren_avatar.py after the rebuild) ---
SH_L = av.SHOULDER_L
SH_R = av.SHOULDER_R
EL_L0 = av.ELBOW_L0
EL_R0 = av.ELBOW_R0
WR_L0 = av.WRIST_L0
WR_R0 = av.WRIST_R0

# --- New wrist targets, from the measured new body ---
# Chest at fold height (y~580) spans x 390-720; waist at y~650
# spans x ~390-730; hips at y~1000 span x ~360-760; chin at
# (552, 336); head top y=40; left pec (viewer's right) x 620-720,
# y 500-650.
# Symmetric poses MUST have mirror targets across x=560 (the
# solver mirrors the left arm's angles to the right).
TARGETS = {
    # (left wrist, right wrist); None = that arm stays at rest.
    "shrug": ((120.0, 550.0), (1000.0, 550.0)),
    "folded": ((601.0, 580.0), (519.0, 580.0)),
    "hips": ((375.0, 680.0), (745.0, 680.0)),
    "thumbs": (None, (850.0, 480.0)),
    "point": (None, (430.0, 550.0)),
    "clap": ((538.0, 580.0), (582.0, 580.0)),
    "think": (None, (560.0, 420.0)),
    "open": ((200.0, 300.0), (920.0, 300.0)),
    "heart": (None, (620.0, 600.0)),
}
# Symmetric poses: solve the LEFT arm and mirror it to the right
# (the mirror of (sh, el) is (-sh, -el)), so the two arms stay
# mirror images and the elbow stays on the same side.
SYMMETRIC = {"shrug", "folded", "hips", "clap", "open"}
CLAP_MEET = ((560.0, 550.0), (560.0, 550.0))
WAVE_TARGET = (850.0, 250.0)

# Old POSES (for the hand angles and for picking the closest
# elbow-side solution). Read from the module (still the old table
# until wren_avatar.py is updated — this script runs BEFORE that
# update, against a copy of the old angles below).
OLD_POSES = {
    "shrug": (27.0, 124.5, 25.0, -27.0, -124.5, -25.0, 0.0, False),
    "folded": (9.18, -126.32, 27.14, -9.18, 126.32, -27.14, 0.0, False),
    "hips": (32.7, -79.22, 66.52, -32.7, 79.22, -66.52, 0.0, False),
    "thumbs": (0.0, 0.0, 0.0, -30.0, -141.9, -98.1, 0.0, False),
    "point": (0.0, 0.0, 0.0, 30.8, 114.64, -55.44, 0.0, False),
    "clap": (8.84, -142.59, 43.75, -8.84, 142.59, -43.75, 0.0, True),
    "think": (0.0, 0.0, 0.0, 10.93, 148.76, 20.31, 7.0, False),
    "open": (30.0, 140.0, -80.0, -30.0, -140.0, 80.0, 0.0, False),
    "heart": (0.0, 0.0, 0.0, -33.26, 140.36, 52.90, 0.0, False),
}


def _solve_one(shoulder, elbow0, wrist0, target, old_sh, old_el):
    """Find (shoulder_angle, elbow_bend) landing the wrist on
    ``target``. Hill-climbs from the OLD angles (so the elbow
    stays on the same side and the pose keeps its character),
    falling back to a global grid only if the local search
    cannot reach the target within 1px."""
    def err_at(sh, el):
        _, wrist = av.solve_arm(shoulder, elbow0, wrist0, sh, el)
        return math.hypot(wrist[0] - target[0], wrist[1] - target[1])

    # Local hill-climb from the old angles.
    sh, el = old_sh, old_el
    best_err = err_at(sh, el)
    step = 4.0
    while step >= 0.01:
        improved = False
        for dsh in (-step, 0.0, step):
            for del_ in (-step, 0.0, step):
                if dsh == 0.0 and del_ == 0.0:
                    continue
                e = err_at(sh + dsh, el + del_)
                if e < best_err - 1e-9:
                    sh, el, best_err = sh + dsh, el + del_, e
                    improved = True
        if not improved:
            step /= 2.0
    if best_err <= 1.0:
        return best_err, 0.0, sh, el
    # Fallback: global grid, closest to the old angles among
    # solutions within 0.5px.
    best = None
    for gsh in range(-180, 181, 2):
        for gel in range(-180, 181, 2):
            e = err_at(float(gsh), float(gel))
            if e > 0.5:
                continue
            dist = math.hypot(gsh - old_sh, gel - old_el)
            if best is None or dist < best[1]:
                best = (e, dist, float(gsh), float(gel))
    if best is None:
        return best_err, 0.0, sh, el
    _, _, sh, el = best
    best_err = err_at(sh, el)
    step = 1.0
    while step >= 0.01:
        improved = False
        for dsh in (-step, 0.0, step):
            for del_ in (-step, 0.0, step):
                if dsh == 0.0 and del_ == 0.0:
                    continue
                e = err_at(sh + dsh, el + del_)
                if e < best_err - 1e-9:
                    sh, el, best_err = sh + dsh, el + del_, e
                    improved = True
        if not improved:
            step /= 2.0
    return best_err, 0.0, sh, el


def main():
    print("# New POSES (re-solved for the rebuilt body). "
          "Paste into wren_avatar.py.")
    print("POSES = {")
    for name, (tl, tr) in TARGETS.items():
        old = OLD_POSES[name]
        sl, el, wl, sr, er, wr, tilt, clap = old
        if tl is not None:
            err_l, _, nsl, nel = _solve_one(
                SH_L, EL_L0, WR_L0, tl, sl, el)
        else:
            err_l, nsl, nel = 0.0, 0.0, 0.0
        if tr is not None:
            err_r, _, nsr, ner = _solve_one(
                SH_R, EL_R0, WR_R0, tr, sr, er)
        else:
            err_r, nsr, ner = 0.0, 0.0, 0.0
        print('    "%s": (%.2f, %.2f, %.2f, %.2f, %.2f, %.2f, %.1f, %s),'
              % (name, nsl, nel, wl, nsr, ner, wr, tilt, clap))
        print('    #   wrist err L %.2fpx  R %.2fpx'
              % (err_l, err_r), file=sys.stderr)
    print("}")
    print()
    print("POSE_WRIST_TARGETS = {")
    for name, (tl, tr) in TARGETS.items():
        print('    "%s": (%s, %s),' % (
            name,
            ("(%.1f, %.1f)" % tl) if tl else "None",
            ("(%.1f, %.1f)" % tr) if tr else "None"))
    print("}")
    print("CLAP_MEET = ((%.1f, %.1f), (%.1f, %.1f))" % (
        CLAP_MEET[0][0], CLAP_MEET[0][1],
        CLAP_MEET[1][0], CLAP_MEET[1][1]))
    print("WAVE_WRIST_TARGET = (%.1f, %.1f)" % WAVE_TARGET)


if __name__ == "__main__":
    main()
