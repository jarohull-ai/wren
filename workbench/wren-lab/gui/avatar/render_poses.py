"""Render every pose of the rebuilt New avatar (plus rest and the
wave) with the real PuppetRenderer, for visual verification.

Run:  python3 -m gui.avatar.render_poses
Writes /tmp/pose_<name>.png (600px wide, dark background).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from gui.avatar.wren_avatar import PuppetRenderer, POSE_NAMES, WAVE

NAMES = list(POSE_NAMES) + [WAVE, None]


def main():
    for name in NAMES:
        label = name if name else "rest"
        r = PuppetRenderer(width=600, variant="new")
        if name is None:
            frame = r.render(t_ms=0, motion=False)
        else:
            # Full pose (hold, p=0.5) with motion on so the pose
            # applies; t_ms=0 keeps the idle sway at phase 0.
            frame = r.render(t_ms=0, pose_name=name, pose_p=0.5,
                             motion=True)
        out = Path("/tmp/pose_%s.png" % label)
        frame.save(out)
        print("wrote %s (%dx%d)" % (out, frame.width, frame.height))


if __name__ == "__main__":
    main()
