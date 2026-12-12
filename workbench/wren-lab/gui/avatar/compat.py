"""Avatar compatibility layer — how the avatar LOADS, never the
avatar itself.

Bunny's order: the avatar must run with past AND future
Python/Pillow versions, without changing it or messing it up.
So nothing in ``wren_avatar.py`` or ``pieces/`` is touched here.
This module sits UNDER the avatar:

* Pillow is needed at three levels in ``wren_avatar.py`` — the
  module top (``from PIL import Image``), ``ImageDraw`` and
  ``ImageTk`` — so with no Pillow that module cannot even import.
  The fallback therefore CANNOT live inside it; it lives here,
  in a module that imports only the standard library at the top
  and imports Pillow (and the live panel) lazily, inside functions.
* The live path uses ONLY the stable Pillow API surface listed in
  ``STABLE_PILLOW_APIS`` — ``Image.open/.convert/.resize/.new/
  .paste/.transform`` with the module constants ``LANCZOS`` /
  ``BILINEAR`` / ``AFFINE``, ``ImageDraw.Draw`` and
  ``ImageTk.PhotoImage``. Those constants and calls exist since
  Pillow 2.7 and remain in Pillow 12; no removed alias (``ANTIALIAS``
  etc.) is used anywhere in the avatar path, and
  ``tests/test_avatar_compat.py`` pins the list. There are no
  version-specific calls to keep up with, past or future — that
  IS the forward/backward compatibility: the loader asks Pillow
  for the stable surface and nothing else.
* When Pillow is absent, :class:`StaticAvatarPanel` shows the
  avatar anyway, as a STILL image: tkinter's built-in
  ``PhotoImage`` can display a PNG but cannot composite or rotate,
  so the fallback cannot animate, cannot do poses or expressions,
  and cannot move its lips. It shows the pre-rendered resting
  frame (generated from the real renderer — see
  ``generate_rest_frames.py``) and says so plainly in the app;
  it never pretends to be the moving avatar.
"""
from pathlib import Path

BG = "#080709"  # Void Black — must match wren_avatar.BG exactly

# The only Pillow API surface the avatar path uses. Pinned by
# tests/test_avatar_compat.py: if the renderer ever reaches for
# anything outside this list, the test fails first.
STABLE_PILLOW_APIS = (
    "Image.open",
    "Image.convert",
    "Image.resize",
    "Image.new",
    "Image.paste",
    "Image.transform",
    "Image.LANCZOS",
    "Image.BILINEAR",
    "Image.AFFINE",
    "ImageDraw.Draw",
    "ImageTk.PhotoImage",
)

# Widths (puppet width, px) the resting frame is pre-rendered at.
# The GUI clamps panel width to [80, 600]; the fallback picks the
# nearest of these. Rendered from the real PuppetRenderer, so the
# art is identical by construction.
REST_FRAME_WIDTHS = (160, 250, 400, 600)

# SINGLE-FILE EDITION: the four resting frames travel inside
# wren.py as base64 (the single-file generator fills this in —
# see build_wren_single_file.py patch_rest_frames). Empty in the
# tree: files are used first, exactly as before, and these copies
# are only the fallback when a file is missing (there is no
# rest_frames/ folder next to the single file).
_EMBEDDED_REST_FRAMES = {}


def _nearest_width(width):
    """The REST_FRAME_WIDTHS entry nearest ``width``."""
    return min(REST_FRAME_WIDTHS, key=lambda w: abs(w - int(width)))


def rest_frames_dir(variant="new"):
    """Directory holding the pre-rendered resting-frame PNGs for
    a variant: ``rest_frames/`` for the new body (default),
    ``rest_frames_signal/`` for the original Signal Wren body.
    Unknown variants fall back to the new body. The check is
    inlined (not imported from wren_avatar) because this module
    must load with no Pillow at all."""
    if variant == "signal":
        return Path(__file__).resolve().parent / "rest_frames_signal"
    return Path(__file__).resolve().parent / "rest_frames"


def rest_frame_path(width, variant="new"):
    """Path of the pre-rendered resting frame nearest ``width``
    for a variant."""
    return rest_frames_dir(variant) / (
        "wren_rest_%d.png" % _nearest_width(width))


def pillow_available():
    """True when Pillow imports. No version check on purpose: the
    avatar uses only the stable APIs in STABLE_PILLOW_APIS, so any
    Pillow that has them — past or future — will do."""
    try:
        import PIL  # noqa: F401
        from PIL import Image, ImageDraw, ImageTk  # noqa: F401
    except Exception:
        return False
    return True


def check_stable_pillow_apis():
    """True when every API in STABLE_PILLOW_APIS exists on the
    installed Pillow. False (never raising) when Pillow is absent
    or an API is missing — the caller then takes the static path."""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:
        return False
    probe = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    checks = {
        "Image.open": callable(getattr(Image, "open", None)),
        "Image.convert": callable(getattr(probe, "convert", None)),
        "Image.resize": callable(getattr(probe, "resize", None)),
        "Image.new": callable(getattr(Image, "new", None)),
        "Image.paste": callable(getattr(probe, "paste", None)),
        "Image.transform": callable(getattr(probe, "transform", None)),
        "Image.LANCZOS": hasattr(Image, "LANCZOS"),
        "Image.BILINEAR": hasattr(Image, "BILINEAR"),
        "Image.AFFINE": hasattr(Image, "AFFINE"),
        "ImageDraw.Draw": callable(getattr(ImageDraw, "Draw", None)),
        "ImageTk.PhotoImage": callable(getattr(ImageTk, "PhotoImage", None)),
    }
    return all(checks[name] for name in STABLE_PILLOW_APIS)


def avatar_panel_class():
    """The panel class the GUI should build.

    The live ``AvatarPanel`` when Pillow (with the stable APIs)
    is present; :class:`StaticAvatarPanel` otherwise. Never
    raises for a missing Pillow — that is the whole point.
    """
    if pillow_available() and check_stable_pillow_apis():
        try:
            from gui.avatar import AvatarPanel
            return AvatarPanel
        except Exception:
            pass
    return StaticAvatarPanel


def static_avatar_panel_class():
    """The no-Pillow fallback panel class, always importable."""
    return StaticAvatarPanel


def estimate_speak_ms_or_none():
    """``wren_avatar.estimate_speak_ms`` when the live avatar can
    load, else None — the static panel has no lips to time."""
    if not (pillow_available() and check_stable_pillow_apis()):
        return None
    try:
        from gui.avatar.wren_avatar import estimate_speak_ms
    except Exception:
        return None
    return estimate_speak_ms


class StaticAvatarPanel:
    """The avatar as a STILL image, for when Pillow is missing.

    Built on tkinter's built-in ``PhotoImage`` only — no Pillow
    anywhere — showing the pre-rendered resting frame nearest the
    requested width. It presents the same minimal interface
    ``gui/app.py`` uses from the live ``AvatarPanel`` (``canvas``,
    ``width``, ``set_avatar_on`` / ``set_motion`` / ``set_speaking``
    / ``set_listening`` / ``set_expression`` / ``stop_expression`` /
    ``pick_for_reply`` / ``request_expression_for_reply`` /
    ``stop``), so the GUI needs no special-casing at the call
    sites: motion, speaking, listening and expressions are
    accepted and stored, and are no-ops, because a still image
    cannot do any of them. ``is_static`` marks it for callers
    that need to know (tests; the app's announce logic).

    Honest limits: no animation, no poses, no expressions, no
    lip movement, no resize re-render (the nearest pre-rendered
    frame is shown; a rebuild at a new width picks a nearer one).
    """

    is_static = True

    def __init__(self, parent, width=300, frames_dir=None, variant="new"):
        import tkinter as tk
        self._tk = tk
        self.width = int(width)
        self.avatar_on = False
        self.motion_on = False
        self.speaking = False
        self.listening = False
        self.variant = variant if variant == "signal" else "new"
        self._frames_dir = Path(frames_dir) if frames_dir else None
        self._photo = None
        self._image_id = None
        path = self._frame_path()
        if path.exists():
            self._photo = tk.PhotoImage(file=str(path))
        elif self._nearest_width() in _EMBEDDED_REST_FRAMES:
            # SINGLE-FILE EDITION: no rest_frames/ folder next to
            # wren.py — use the PNG embedded in this file.
            # PhotoImage takes base64 data directly, no temp file.
            self._photo = tk.PhotoImage(
                data=_EMBEDDED_REST_FRAMES[self._nearest_width()])
        else:
            raise FileNotFoundError(
                "avatar resting frame missing: %s" % path)
        # Canvas size comes from the PNG itself, so the still
        # frame is shown at exactly its rendered size.
        self.canvas = tk.Canvas(
            parent, width=self._photo.width(),
            height=self._photo.height(), bg=BG,
            highlightthickness=0, bd=0)
        self.canvas._theme_keep_bg = True
        self._image_id = self.canvas.create_image(
            0, 0, anchor="nw", image=self._photo)

    def _nearest_width(self):
        return _nearest_width(self.width)

    def _frame_path(self):
        if self._frames_dir is not None:
            return self._frames_dir / (
                "wren_rest_%d.png" % self._nearest_width())
        return rest_frame_path(self.width, self.variant)

    def set_variant(self, variant):
        """The still fallback cannot re-render, so flipping the
        variant needs a panel rebuild (the GUI does that). Stored
        here so a rebuilt panel shows the right frame."""
        self.variant = variant if variant == "signal" else "new"
        return self.variant

    # -- the interface gui/app.py uses, mirrored from AvatarPanel --
    def set_avatar_on(self, on):
        """On = show the still frame; off = blank panel."""
        self.avatar_on = bool(on)
        if not self.canvas.winfo_exists():
            return
        if self.avatar_on:
            if self._image_id is None:
                self._image_id = self.canvas.create_image(
                    0, 0, anchor="nw", image=self._photo)
        else:
            self.canvas.delete("all")
            self._image_id = None

    def set_motion(self, on):
        """Accepted and stored; a still image has no motion to
        start or stop, so this changes nothing visible."""
        self.motion_on = bool(on)

    def set_speaking(self, speaking):
        """Accepted and stored; the still frame's lips never move."""
        self.speaking = bool(speaking)

    def set_listening(self, listening):
        """Accepted and stored; nothing pauses — nothing moves."""
        self.listening = bool(listening)

    def set_expression(self, name):
        """Expressions need the live renderer; always False."""
        return False

    def stop_expression(self):
        """No pose can be playing; nothing to stop."""
        return None

    def pick_for_reply(self, reply_text, now_ms=None):
        """No expression can be picked without the live panel."""
        return None

    def request_expression_for_reply(self, reply_text):
        """Never plays an expression; always None."""
        return None

    def stop(self):
        """No tick loop exists; nothing to stop."""
        return None
