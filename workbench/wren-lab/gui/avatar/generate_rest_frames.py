"""Regenerate the pre-rendered resting frames for the no-Pillow
fallback panel (see ``gui/avatar/compat.py``).

Runs the EXISTING ``PuppetRenderer.render()`` — nothing here is
hand-drawn, so the frames are the real avatar art by construction,
at rest (``motion=False``: no idle sway, no breathing, no lips).
Generates BOTH variants: the new body into ``rest_frames/``
(the default) and the original Signal Wren body into
``rest_frames_signal/``. Re-run whenever the pieces or the
renderer change::

    python3 -m gui.avatar.generate_rest_frames

Needs Pillow (it runs the real renderer); the fallback panel that
*uses* these PNGs needs only tkinter's built-in PhotoImage.
"""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE))

from gui.avatar.compat import REST_FRAME_WIDTHS, rest_frames_dir  # noqa: E402
from gui.avatar.wren_avatar import PuppetRenderer  # noqa: E402


def main():
    for variant in ("new", "signal"):
        out_dir = rest_frames_dir(variant)
        out_dir.mkdir(parents=True, exist_ok=True)
        for width in REST_FRAME_WIDTHS:
            renderer = PuppetRenderer(width=width, variant=variant)
            frame = renderer.render(t_ms=0, motion=False)
            path = out_dir / ("wren_rest_%d.png" % width)
            frame.save(path)
            print("wrote %s (%dx%d)" % (path, frame.width, frame.height))


if __name__ == "__main__":
    main()
