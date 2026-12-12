"""Blinking-eye header icon for Wren PC (V15, added 2026-11-10
~20:47 — Bunny: "a little detail that will bring life to the
app and be popular").

The FIXED standard header icon on PC: a single mechanical
robot eye that blinks like a shutter every ~3.4s (closed
~150ms), shows a cyan ring while listening, glances while
thinking, and pulses its pupil while speaking. NO switch, NO
choice, NOT changeable, NOT replaceable — on PC the eye is
the standard, the same as NS PC. (Android keeps the STILL /
LIVE choice; PC does not.)

Ported natively in Tkinter canvas from the same behaviour as
NS PC's LiveAvatar / NS Android's LiveAvatar: blink/shutter,
listening ring, thinking glance, speaking pulse. Wren-native
code and colours (dark metal housing, violet segmented iris,
cyan ring — the robot-eye family), written for this tree, not
copied. The pieced full-body avatar on the Chat tab stays as
it is; this eye is the small header icon above it.

Honesty: the speaking pulse is an aperture dilating pulse,
NOT true lip-sync — there is no mouth on a robot eye. No
engine, no model, no download; pure Tkinter drawing, offline.

The pure maths (blink_open, speaking_pulse, aperture_radius,
eye_shift, ring_radius, geometry) has no Tk dependency, so it
is unit-testable without a GUI.
"""

import math

BG = "#080709"          # Void Black — must match the app header exactly
HOUSING = "#1e1e2a"     # dark metal housing
HOUSING_EDGE = "#3E1991"  # Hex Purple
CYAN = "#38AFCD"       # Sky Cyan
EYE_VIOLET = "#7b2ff7"
DARK = "#0d0a1a"       # aperture / socket dark
PALE = "#F9EFD6"

STATES = ("idle", "listening", "speaking", "thinking")
SEGMENTS = 8            # segmented iris: 8 plates with dark gaps
BLINK_CYCLE_MS = 3400   # a blink every ~3.4s
BLINK_CLOSED_MS = 150   # closed for ~150ms


def blink_open(t_ms):
    """Eye openness 0..1. Blinks every ~3.4s, closed ~150ms.
    Pure function of time so it is unit-testable without a GUI.
    A blink reads as a mechanical shutter closing vertically."""
    cycle = t_ms % BLINK_CYCLE_MS
    if cycle < BLINK_CLOSED_MS:
        return 0.12
    return 1.0


def speaking_pulse(state, t_ms):
    """Speaking pulse 0..1. Pulses while speaking; 0 otherwise.
    This drives the aperture dilation only — it is NOT lip-sync,
    and there is no mouth on a robot eye."""
    if state != "speaking":
        return 0.0
    return 1.0 if (t_ms // 100) % 2 == 0 else 0.25


def aperture_radius(state, t_ms, iris_r):
    """Aperture (pupil) radius: dilates while speaking, steady otherwise."""
    base = iris_r * 0.52
    if state == "speaking":
        return base * (0.75 + 0.45 * speaking_pulse(state, t_ms))
    if state == "listening":
        return iris_r * 0.62
    return base


def eye_shift(state, t_ms):
    """Horizontal eye offset in fractions of eye width (thinking glances)."""
    if state != "thinking":
        return 0.0
    return 0.25 * math.sin(t_ms / 900.0)


def ring_radius(state, t_ms, base):
    """Listening ring radius: gentle pulse; 0 when not listening."""
    if state != "listening":
        return 0
    return base * (1.0 + 0.08 * math.sin(t_ms / 300.0))


def geometry(w, h, state, t_ms):
    """All eye coordinates, scaled to any canvas size. No Tk dependency.
    The eye fills the short side of the canvas, so it stays readable
    at header size as well as larger sizes."""
    cx, cy = w / 2.0, h / 2.0
    housing_r = min(w, h) * 0.46
    iris_r = housing_r * 0.72
    return {
        "bg": BG,
        "eye_center": (cx + eye_shift(state, t_ms) * housing_r * 0.12, cy),
        "housing_r": housing_r,
        "iris_r": iris_r,
        "aperture_r": aperture_radius(state, t_ms, iris_r),
        "eye_open": blink_open(t_ms),
        "speaking_pulse": speaking_pulse(state, t_ms),
        "ring_r": ring_radius(state, t_ms, min(w, h) * 0.49),
        "segments": SEGMENTS,
    }


class LiveEye:
    """Tkinter Canvas wrapper. get_state() -> one of STATES
    (default idle). Animation is a 120ms after() loop; it draws
    only on its own canvas, whose background is BG with no
    border, so the canvas itself is invisible against the header
    background. The eye is the fixed standard header icon — no
    switch, no setting, always on while the app is open."""

    def __init__(self, parent, width, height, get_state=None):
        import tkinter as tk
        self.canvas = tk.Canvas(parent, width=width, height=height,
                                bg=BG, highlightthickness=0, bd=0)
        self.width, self.height = width, height
        self.get_state = get_state or (lambda: "idle")
        self._t = 0
        self._alive = True
        self._tick()

    def _tick(self):
        if not self._alive:
            return
        try:
            if self.canvas.winfo_exists():
                self.draw()
        except Exception:
            pass
        self._t += 120
        try:
            self.canvas.after(120, self._tick)
        except Exception:
            pass

    def stop(self):
        self._alive = False

    def draw(self):
        c = self.canvas
        w, h = self.width, self.height
        state = self.get_state()
        if state not in STATES:
            state = "idle"
        g = geometry(w, h, state, self._t)
        c.delete("all")
        # Listening ring first (behind the housing), only when listening.
        if g["ring_r"]:
            c.create_oval(w / 2 - g["ring_r"], h / 2 - g["ring_r"],
                          w / 2 + g["ring_r"], h / 2 + g["ring_r"],
                          outline=CYAN, width=3)
        ecx, ecy = g["eye_center"]
        hr = g["housing_r"]
        # Blink = vertical shutter: the whole eye squashes to a slit.
        eh = max(2.0, hr * g["eye_open"])
        ir = g["iris_r"]
        ih = max(2.0, ir * g["eye_open"])
        ap = g["aperture_r"]
        aph = max(2.0, ap * g["eye_open"])
        # Housing: dark metal disc + violet edge + thin cyan outer ring.
        c.create_oval(ecx - hr, ecy - eh, ecx + hr, ecy + eh,
                      fill=HOUSING, outline=HOUSING_EDGE,
                      width=max(2, int(w * 0.02)))
        c.create_oval(ecx - hr - 2, ecy - eh - 2, ecx + hr + 2, ecy + eh + 2,
                      outline=CYAN, width=1)
        # Segmented iris: violet disc, then dark radial gaps between plates.
        c.create_oval(ecx - ir, ecy - ih, ecx + ir, ecy + ih,
                      fill=EYE_VIOLET, outline="")
        for i in range(SEGMENTS):
            ang = 2 * math.pi * i / SEGMENTS
            c.create_line(ecx + ap * 0.6 * math.cos(ang),
                          ecy - aph * 0.6 * math.sin(ang),
                          ecx + ir * math.cos(ang),
                          ecy - ih * math.sin(ang),
                          fill=DARK, width=max(2, int(hr * 0.04)))
        # Aperture pupil: dark disc with a cyan rim, dilating while speaking.
        c.create_oval(ecx - ap, ecy - aph, ecx + ap, ecy + aph,
                      fill=DARK, outline=CYAN, width=2)
        # Glint: one small pale dot, upper-left of the pupil, when open.
        if g["eye_open"] > 0.3:
            gr = max(2.0, ap * 0.16)
            c.create_oval(ecx - ap * 0.38 - gr, ecy - aph * 0.38 - gr,
                          ecx - ap * 0.38 + gr, ecy - aph * 0.38 + gr,
                          fill=PALE, outline="")
        # Housing bolts: four small dots on the ring diagonals.
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            bx, by = ecx + sx * hr * 0.70, ecy + sy * eh * 0.70
            br = max(2.0, hr * 0.05)
            c.create_oval(bx - br, by - br, bx + br, by + br,
                          fill=CYAN, outline="")
        # Shutter line across the middle when nearly closed.
        if g["eye_open"] <= 0.3:
            c.create_line(ecx - hr, ecy, ecx + hr, ecy, fill=DARK, width=3)
