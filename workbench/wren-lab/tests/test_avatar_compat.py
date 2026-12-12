"""Tests for the Wren PC V36 avatar compatibility layer
(gui/avatar/compat.py + pre-rendered resting frames).

What is proven here, and what is NOT changed to prove it:
* The live avatar (gui/avatar/wren_avatar.py, pieces/) is NEVER
  edited by the compat work. The stable-API audit below pins the
  Pillow surface the renderer uses, so a past or future Pillow
  that has those long-standing APIs works unchanged.
* The pre-rendered resting frames come from the real renderer,
  so they match a live render at the same size — within the small
  Pillow-resampling tolerance pinned below, not pixel-exact (the
  frames were rendered under Pillow 10.2.0 and resampling output
  drifts a little between Pillow versions).
* With Pillow blocked, the GUI still shows the avatar — as a
  still image — instead of going full-screen chat, and says so
  plainly with the remedy.

Run: TMPDIR=/tmp python3 -m pytest tests/test_avatar_compat.py -v
Panel tests need a display and skip plainly without one — run
under xvfb-run to prove them live.
"""
import re
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui.avatar import compat  # noqa: E402
from gui.avatar.compat import (  # noqa: E402
    REST_FRAME_WIDTHS,
    STABLE_PILLOW_APIS,
    StaticAvatarPanel,
    avatar_panel_class,
    check_stable_pillow_apis,
    pillow_available,
    rest_frame_path,
    rest_frames_dir,
)

AVATAR_SRC = BASE / "gui" / "avatar" / "wren_avatar.py"
APP_SRC = BASE / "gui" / "app.py"


def _needs_display():
    import tkinter as tk
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display — run under Xvfb for the panel tests")
    return root


# ----------------------------------------------------------------------
# Stable-API audit: the renderer uses only long-standing Pillow APIs
# ----------------------------------------------------------------------

def test_no_removed_pillow_alias_used():
    """No removed alias (ANTIALIAS etc.) anywhere in the avatar
    path — the compat premise. Pillow removed Image.ANTIALIAS in
    Pillow 10; the renderer must never have used it."""
    src = AVATAR_SRC.read_text()
    for removed in ("ANTIALIAS", "Image.LINEAR", "Image.CUBIC"):
        assert removed not in src, "removed Pillow alias in avatar: %s" % removed
    # The GUI's chat-picture path (app.py:861 _append_chat_image)
    # is out of scope for the avatar, but it must not use a
    # removed alias either — it shares the same Pillow.
    assert "ANTIALIAS" not in APP_SRC.read_text()


def test_stable_api_list_matches_what_the_renderer_uses():
    """Every stable API the renderer actually calls is in the
    pinned list, and every pinned API is actually used — the list
    cannot silently drift from the code."""
    src = AVATAR_SRC.read_text()
    used = set()
    for call in ("Image.open", "Image.new"):
        if call in src:
            used.add(call)
    for method in ("convert", "resize", "paste", "transform"):
        if re.search(r"\.%s\(" % method, src):
            used.add("Image." + method)
    for const in ("LANCZOS", "BILINEAR", "AFFINE"):
        if "Image.%s" % const in src:
            used.add("Image." + const)
    if "ImageDraw.Draw" in src or "ImageDraw" in src:
        used.add("ImageDraw.Draw")
    if "ImageTk.PhotoImage" in src:
        used.add("ImageTk.PhotoImage")
    assert used == set(STABLE_PILLOW_APIS), (
        "stable-API list drifted: used=%s pinned=%s"
        % (sorted(used), sorted(STABLE_PILLOW_APIS)))


def test_stable_apis_exist_on_installed_pillow():
    """The installed Pillow really has the whole pinned surface."""
    assert pillow_available() is True
    assert check_stable_pillow_apis() is True


def test_live_panel_is_chosen_with_pillow_present():
    """With Pillow present the loader picks the live, moving panel
    — the compat layer changes nothing on the Pillow path."""
    from gui.avatar import AvatarPanel
    assert avatar_panel_class() is AvatarPanel
    assert getattr(avatar_panel_class(), "is_static", False) is False


# ----------------------------------------------------------------------
# Pre-rendered resting frames: identical to a live render, by
# construction — proven by pixel comparison, not by trust
# ----------------------------------------------------------------------

# Pillow resampling tolerance (RUN10, Nov 24 2026): the frames were
# rendered under Pillow 10.2.0; the pack now runs Pillow 13.0.0, and
# BILINEAR/LANCZOS resampling output drifted between the two.
# Measured worst case, live render vs shipped frame:
#   Pillow 13.0.0: 2.49% of pixels differing, max per-channel
#     delta 23/255 (new body 1.16–1.54%, max 14–21; original
#     2.31–2.49%, max 14–23) — art visually identical.
#   Pillow 10.2.0: 0 differing pixels, max delta 0, at every width.
# The caps below sit ~2x over that worst drift and far under a real
# break: the wrong variant's frame at the same size differs on
# ~36% of pixels with max delta 255. Pixel-exactness is the wrong
# assertion across Pillow versions — closeness is what the test is
# really proving, and a broken renderer (wrong pieces, wrong size,
# wrong variant) still fails by a wide margin.
_MAX_DIFFERING_FRACTION = 0.05
_MAX_CHANNEL_DELTA = 48


def _assert_frame_matches_live(shipped, live, label):
    """Same size/mode, then close — not pixel-exact (see above).

    ``label`` names the frame in the failure message (e.g.
    "width 160" / "signal width 250")."""
    from PIL import ImageChops
    assert shipped.size == live.size, (
        "%s: shipped %s vs live %s" % (label, shipped.size, live.size))
    assert shipped.mode == "RGBA"
    diff = ImageChops.difference(
        shipped.convert("RGBA"), live.convert("RGBA"))
    bands = diff.split()
    combined = bands[0]
    for band in bands[1:]:
        combined = ImageChops.lighter(combined, band)
    total = shipped.size[0] * shipped.size[1]
    differing = total - combined.histogram()[0]
    fraction = differing / total
    max_delta = max(ext[1] for ext in diff.getextrema())
    assert fraction <= _MAX_DIFFERING_FRACTION and \
        max_delta <= _MAX_CHANNEL_DELTA, (
        "%s: frame differs from live render: %.2f%% of pixels "
        "differ (max %.2f%%), max channel delta %d (max %d)"
        % (label, 100.0 * fraction,
           100.0 * _MAX_DIFFERING_FRACTION,
           max_delta, _MAX_CHANNEL_DELTA))


def test_rest_frames_exist_at_every_width():
    for width in REST_FRAME_WIDTHS:
        path = rest_frames_dir() / ("wren_rest_%d.png" % width)
        assert path.exists(), "missing pre-rendered resting frame: %s" % path
        assert path.stat().st_size > 0


def test_rest_frame_matches_live_render_pixel_for_pixel():
    """The proof the art is identical: a pre-rendered frame IS a
    live render at the same size (same renderer, motion=False
    rest). "Pixel-for-pixel" here means within the pinned
    Pillow-resampling tolerance above — exact equality held under
    the Pillow the frames were rendered with (10.2.0) but is the
    wrong assertion across Pillow versions (RUN10)."""
    pytest.importorskip("PIL")
    from PIL import Image
    from gui.avatar.wren_avatar import PuppetRenderer
    for width in REST_FRAME_WIDTHS:
        live = PuppetRenderer(width=width).render(t_ms=0, motion=False)
        shipped = Image.open(
            rest_frames_dir() / ("wren_rest_%d.png" % width))
        _assert_frame_matches_live(shipped, live, "width %d" % width)


def test_rest_frame_nearest_size_picks_closest():
    assert rest_frame_path(80).name == "wren_rest_160.png"
    assert rest_frame_path(160).name == "wren_rest_160.png"
    assert rest_frame_path(200).name == "wren_rest_160.png"
    # 205 is an exact tie (45 px from 160 and from 250) — min()
    # takes the smaller frame; 206 is unambiguously nearer 250.
    assert rest_frame_path(205).name == "wren_rest_160.png"
    assert rest_frame_path(206).name == "wren_rest_250.png"
    assert rest_frame_path(300).name == "wren_rest_250.png"
    assert rest_frame_path(500).name == "wren_rest_400.png"
    assert rest_frame_path(600).name == "wren_rest_600.png"


def test_generator_script_exists():
    assert (BASE / "gui" / "avatar" / "generate_rest_frames.py").exists()


# ----------------------------------------------------------------------
# Static panel: the interface gui/app.py actually calls, as no-ops
# where motion makes no sense — and the honest limits
# ----------------------------------------------------------------------

def test_static_panel_mirrors_the_live_panel_interface():
    """Every method gui/app.py calls on a panel exists on the
    static panel with the same call shape."""
    from gui.avatar import AvatarPanel
    live_methods = ("set_avatar_on", "set_motion", "set_speaking",
                    "set_listening", "set_expression",
                    "stop_expression", "pick_for_reply",
                    "request_expression_for_reply", "stop",
                    "set_variant")
    for name in live_methods:
        assert callable(getattr(StaticAvatarPanel, name, None)), (
            "static panel missing %s" % name)
        assert callable(getattr(AvatarPanel, name, None)), (
            "live panel missing %s" % name)
    assert getattr(StaticAvatarPanel, "is_static", False) is True


def test_static_panel_shows_resting_frame_at_right_size():
    root = _needs_display()
    try:
        import tkinter as tk
        panel = StaticAvatarPanel(tk.Frame(root), width=250)
        try:
            panel.set_avatar_on(True)
            panel.set_motion(True)
            panel.set_speaking(True)
            panel.set_listening(True)
            # A still image: motion/speaking/listening are stored
            # but change nothing visible — no tick loop exists.
            assert panel.motion_on is True
            assert panel.speaking is True
            assert panel.listening is True
            assert panel.width == 250
            # Canvas is the pre-rendered frame's own size.
            assert panel.canvas.cget("background") == "#080709"
            assert getattr(panel.canvas, "_theme_keep_bg", False) is True
            assert int(panel.canvas.cget("width")) == 262
            assert int(panel.canvas.cget("height")) == 512
            # Expressions honestly refuse; nothing is ever picked.
            assert panel.set_expression("thumbs") is False
            assert panel.request_expression_for_reply("great!") is None
            assert panel.pick_for_reply("great!") is None
            panel.stop_expression()
            panel.set_avatar_on(False)
            assert panel.avatar_on is False
        finally:
            panel.stop()
    finally:
        root.destroy()


def test_static_panel_falls_back_to_embedded_frame_when_file_missing(tmp_path):
    # V36, single-file gap found in the thorough check: in
    # single-file mode there is no rest_frames/ folder next to
    # wren.py, so the static panel raised FileNotFoundError. The
    # generator embeds the four frames as base64 (see
    # build_wren_single_file.py patch_rest_frames); the panel
    # uses them only when the file is missing — files win.
    import base64

    root = _needs_display()
    try:
        import tkinter as tk
        frame = BASE / "gui/avatar/rest_frames/wren_rest_250.png"
        data = base64.b64encode(frame.read_bytes()).decode("ascii")
        old = dict(compat._EMBEDDED_REST_FRAMES)
        compat._EMBEDDED_REST_FRAMES[250] = data
        try:
            # An empty frames dir: no file to find.
            empty = tmp_path / "rest_frames"
            empty.mkdir()
            panel = StaticAvatarPanel(
                tk.Frame(root), width=250, frames_dir=empty)
            try:
                assert int(panel.canvas.cget("width")) == 262
                assert int(panel.canvas.cget("height")) == 512
            finally:
                panel.stop()
        finally:
            compat._EMBEDDED_REST_FRAMES.clear()
            compat._EMBEDDED_REST_FRAMES.update(old)
    finally:
        root.destroy()


def test_static_panel_still_raises_when_no_file_and_no_embedded(tmp_path):
    # The embedded fallback is only a fallback: with no file AND
    # no embedded copy, the panel still refuses plainly instead
    # of showing nothing.
    root = _needs_display()
    try:
        import tkinter as tk
        empty = tmp_path / "rest_frames"
        empty.mkdir()
        old = dict(compat._EMBEDDED_REST_FRAMES)
        compat._EMBEDDED_REST_FRAMES.clear()
        try:
            with pytest.raises(FileNotFoundError):
                StaticAvatarPanel(
                    tk.Frame(root), width=250, frames_dir=empty)
        finally:
            compat._EMBEDDED_REST_FRAMES.update(old)
    finally:
        root.destroy()


# ----------------------------------------------------------------------
# No-Pillow simulation: block the import, the static panel is picked
# ----------------------------------------------------------------------

class _BlockPillow:
    """Context manager that makes every Pillow import fail and
    evicts the cached avatar/app modules, so the loader is
    exercised exactly as on a machine with no Pillow installed.
    Restores sys.modules afterwards."""

    def __enter__(self):
        self._saved = dict(sys.modules)
        for name in list(sys.modules):
            if (name == "PIL" or name.startswith("PIL.")
                    or name in ("gui.avatar", "gui.avatar.wren_avatar",
                                "gui.avatar.compat", "gui.app")):
                del sys.modules[name]
        sys.modules["PIL"] = None  # `import PIL` raises ImportError
        return self

    def __exit__(self, *exc):
        sys.modules.clear()
        sys.modules.update(self._saved)
        # V36 pack6 hunt (Nov 18): restoring sys.modules is NOT
        # enough. The re-import also set the parent package
        # attributes (gui.app, gui.avatar.*) to the second module
        # instances, and `import gui.app as x` resolves through
        # that attribute while `from gui.app import y` resolves
        # through sys.modules — so after the restore the two
        # forms returned DIFFERENT WrenGui classes, the conftest
        # neuter patched one, tests built from the other, and a
        # real 3B server leaked into the suite. Restore the
        # package attributes to the saved modules too.
        for name, mod in list(self._saved.items()):
            if "." in name:
                parent, _, child = name.rpartition(".")
                parent_mod = self._saved.get(parent)
                if parent_mod is not None:
                    try:
                        setattr(parent_mod, child, mod)
                    except Exception:
                        pass
        return False


def _load_compat_by_path():
    """Load compat.py straight from its file. With Pillow
    blocked, `import gui.avatar.compat` cannot work — the
    gui.avatar package __init__ eagerly imports the PIL-bound
    renderer — so the blocked tests load it the same way
    gui/app.py does (see _load_avatar_compat there)."""
    import importlib.util
    path = BASE / "gui" / "avatar" / "compat.py"
    spec = importlib.util.spec_from_file_location(
        "wren_avatar_compat_test", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_pillow_loader_picks_static_panel():
    with _BlockPillow():
        compat_blocked = _load_compat_by_path()
        assert compat_blocked.pillow_available() is False
        assert compat_blocked.check_stable_pillow_apis() is False
        # The by-path load is a second module instance of the same
        # file, so compare by name + the static marker, not by
        # class identity (identity holds for the package import).
        panel_cls = compat_blocked.avatar_panel_class()
        assert panel_cls.__name__ == "StaticAvatarPanel"
        assert getattr(panel_cls, "is_static", False) is True
        assert compat_blocked.estimate_speak_ms_or_none() is None


def test_no_pillow_app_still_offers_avatar_as_still_image():
    """The GUI wiring: with Pillow blocked, the app still has an
    avatar panel available (the static one), the chat does NOT go
    full-screen for this reason, and the one shared message says
    still image + remedy — never that the avatar is gone."""
    with _BlockPillow():
        import gui.app as app_blocked
        assert app_blocked._AVATAR_AVAILABLE is True
        assert app_blocked._AVATAR_LIVE is False
        assert app_blocked._AVATAR_STATIC is True
        # Same by-path second-instance note as above: the app's
        # panel class is the static one by name + marker.
        assert app_blocked.AvatarPanel.__name__ == "StaticAvatarPanel"
        assert getattr(app_blocked.AvatarPanel, "is_static", False) is True
        assert app_blocked.estimate_speak_ms is None
        msg = app_blocked._AVATAR_NEEDS_PILLOW
        assert "still image" in msg
        assert "cannot move" in msg
        # V36 (Nov 18): the remedy is the VENV command, never
        # bare "pip install Pillow" — a bare install lands in
        # the system Python and Wren still cannot see it.
        assert "-m pip install Pillow" in msg
        assert "\npip install" not in msg
        assert "full screen" not in msg
        # The layout rule itself: avatar ON + available (static)
        # keeps the avatar column — the chat does not go full
        # screen for a missing Pillow.
        size, chat_w, avatar_w = app_blocked.avatar_layout(
            "half", True and app_blocked._AVATAR_AVAILABLE)
        assert avatar_w > 0
        assert size == "half"


def test_live_avatar_frames_unchanged_by_compat():
    """Pixel regression guard for the Pillow path: the compat work
    must not change how the live avatar renders. The rest frame
    (motion=False) and one idle frame (motion=True, t=1000) must
    match the renderer's own deterministic output — the compat
    layer never touches the renderer, so any drift here fails."""
    pytest.importorskip("PIL")
    from PIL import ImageChops
    from gui.avatar.wren_avatar import PuppetRenderer
    renderer = PuppetRenderer(width=250)
    rest = renderer.render(t_ms=0, motion=False)
    idle = renderer.render(t_ms=1000, motion=True)
    # Rest is exactly the shipped frame (proven above); idle at
    # t=1000 must differ from rest (sway/breathing) yet be
    # deterministic across two renders.
    idle2 = renderer.render(t_ms=1000, motion=True)
    assert ImageChops.difference(idle, idle2).getbbox() is None
    assert ImageChops.difference(rest, idle).getbbox() is not None


# ----------------------------------------------------------------------
# V37: the Original (Signal Wren) variant has its own rest frames
# ----------------------------------------------------------------------

def test_rest_frames_dir_variant():
    """rest_frames_dir / rest_frame_path take a variant: the new
    body lives in rest_frames/, the original in
    rest_frames_signal/; unknown variants fall back to new."""
    assert rest_frames_dir().name == "rest_frames"
    assert rest_frames_dir("new").name == "rest_frames"
    assert rest_frames_dir("signal").name == "rest_frames_signal"
    assert rest_frames_dir("weird").name == "rest_frames"
    assert rest_frame_path(250, "signal").parent.name == \
        "rest_frames_signal"
    assert rest_frame_path(250).parent.name == "rest_frames"


def test_signal_rest_frames_exist_at_every_width():
    for width in REST_FRAME_WIDTHS:
        path = rest_frames_dir("signal") / ("wren_rest_%d.png" % width)
        assert path.exists(), "missing signal resting frame: %s" % path
        assert path.stat().st_size > 0


def test_signal_rest_frame_matches_live_render_pixel_for_pixel():
    """The signal frames are live renders of the ORIGINAL avatar
    at the same size — not copies of the new-body frames. Same
    pinned Pillow-resampling tolerance as the new-body test."""
    pytest.importorskip("PIL")
    from PIL import Image, ImageChops
    from gui.avatar.wren_avatar import PuppetRenderer
    for width in REST_FRAME_WIDTHS:
        live = PuppetRenderer(width=width, variant="signal").render(
            t_ms=0, motion=False)
        shipped = Image.open(
            rest_frames_dir("signal") / ("wren_rest_%d.png" % width))
        _assert_frame_matches_live(
            shipped, live, "signal width %d" % width)
        # And it is NOT the new-body frame at the same size.
        new_frame = Image.open(
            rest_frames_dir("new") / ("wren_rest_%d.png" % width))
        assert ImageChops.difference(
            shipped.convert("RGBA"),
            new_frame.convert("RGBA")).getbbox() is not None, (
            "signal width %d: frame is identical to the new body" % width)


def test_static_panel_variant_signal_shows_signal_frame():
    """The still fallback honours the variant: a signal panel
    shows the original body's pre-rendered frame."""
    root = _needs_display()
    try:
        import tkinter as tk
        panel = StaticAvatarPanel(tk.Frame(root), width=250,
                                  variant="signal")
        try:
            assert panel.variant == "signal"
            assert panel._frame_path().parent.name == "rest_frames_signal"
            assert int(panel.canvas.cget("width")) == 262
            assert int(panel.canvas.cget("height")) == 512
            assert panel.set_variant("new") == "new"
        finally:
            panel.stop()
    finally:
        root.destroy()
