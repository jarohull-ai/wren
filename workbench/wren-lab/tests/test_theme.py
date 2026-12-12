"""Tests for the window colour (Theme).

The store is plain functions over one small JSON file — save /
load / invalid-colour fallback / reset — tested without a
display. The GUI test builds the real window under Xvfb and
proves applying a colour changes the root window, the tab
frames and the chat log; it skips plainly with no display.
"""

import sys
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import theme as thememod

FEATURES = BASE / "SWITCHES_AND_FEATURES.md"


def test_valid_colors():
    assert thememod.is_valid_color("#d9d9d9")
    assert thememod.is_valid_color("#2B2F36")
    assert not thememod.is_valid_color("d9d9d9")
    assert not thememod.is_valid_color("#d9d")
    assert not thememod.is_valid_color("#d9d9d9ff")
    assert not thememod.is_valid_color("#gggggg")
    assert not thememod.is_valid_color("")
    assert not thememod.is_valid_color(None)
    assert not thememod.is_valid_color(123)


def test_presets_all_valid_and_default_first():
    assert thememod.PRESETS[0][1] == thememod.DEFAULT_COLOR
    assert thememod.PRESETS[0][0] == "Default grey"
    for _name, color in thememod.PRESETS:
        assert thememod.is_valid_color(color), color
    assert len({c for _n, c in thememod.PRESETS}) == len(thememod.PRESETS)


def test_preset_name_and_text_on():
    assert thememod.preset_name("#dfe9f5") == "Soft blue"
    assert thememod.preset_name("#123456") == "Custom colour"
    assert thememod.text_on("#2b2f36") == "white"
    assert thememod.text_on("#f5efe0") == "black"


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "theme.json"
    ok, msg = thememod.save_theme("#dfe9f5", path)
    assert ok, msg
    color, note = thememod.load_theme(path)
    assert color == "#dfe9f5"
    assert "saved" in note


def test_save_refuses_invalid_color_and_writes_nothing(tmp_path):
    path = tmp_path / "theme.json"
    ok, msg = thememod.save_theme("#dfe9f5", path)
    assert ok
    ok, msg = thememod.save_theme("not-a-colour", path)
    assert not ok, msg
    assert "not a colour" in msg
    color, _note = thememod.load_theme(path)
    assert color == "#dfe9f5", "a refused save must not change the file"
    ok, _msg = thememod.save_theme(None, path)
    assert not ok


def test_load_missing_file_falls_back_to_default(tmp_path):
    color, note = thememod.load_theme(tmp_path / "no-such-file.json")
    assert color == thememod.DEFAULT_COLOR
    assert "default" in note


def test_load_corrupt_file_falls_back_to_default(tmp_path):
    path = tmp_path / "theme.json"
    path.write_text("{not json", encoding="utf-8")
    color, note = thememod.load_theme(path)
    assert color == thememod.DEFAULT_COLOR
    assert "default" in note


def test_load_invalid_stored_color_falls_back_to_default(tmp_path):
    path = tmp_path / "theme.json"
    path.write_text('{"color": "banana", "default": "#d9d9d9"}',
                    encoding="utf-8")
    color, note = thememod.load_theme(path)
    assert color == thememod.DEFAULT_COLOR
    assert "default" in note
    path.write_text('{"color": 42}', encoding="utf-8")
    color, _note = thememod.load_theme(path)
    assert color == thememod.DEFAULT_COLOR
    path.write_text('["not", "a", "dict"]', encoding="utf-8")
    color, _note = thememod.load_theme(path)
    assert color == thememod.DEFAULT_COLOR


def test_reset_returns_to_default(tmp_path):
    path = tmp_path / "theme.json"
    ok, _msg = thememod.save_theme("#2b2f36", path)
    assert ok
    ok, msg = thememod.reset_theme(path)
    assert ok, msg
    color, _note = thememod.load_theme(path)
    assert color == thememod.DEFAULT_COLOR


def test_features_file_names_the_theme():
    text = FEATURES.read_text(encoding="utf-8")
    assert "### Window colour — no new switch (Theme)" in text
    assert "Pick a colour" in text
    assert "Pick a text colour" in text


# --- Text colour: the same file, the same shape -------------------

def test_default_text_color_follows_the_window():
    # No pick saved: black on a light window, white on a dark
    # one — the default text colour is whatever it is today.
    assert thememod.default_text_color("#d9d9d9") == "black"
    assert thememod.default_text_color("#f5efe0") == "black"
    assert thememod.default_text_color("#2b2f36") == "white"
    assert thememod.default_text_color("not-a-colour") == "black"


def test_save_and_load_text_color_round_trip(tmp_path):
    path = tmp_path / "theme.json"
    ok, msg = thememod.save_text_color("#123456", path)
    assert ok, msg
    pick, note = thememod.load_text_color(path)
    assert pick == "#123456"
    assert "saved" in note


def test_save_text_color_refuses_invalid_and_writes_nothing(tmp_path):
    path = tmp_path / "theme.json"
    ok, _msg = thememod.save_text_color("#123456", path)
    assert ok
    ok, msg = thememod.save_text_color("not-a-colour", path)
    assert not ok, msg
    assert "not a colour" in msg
    pick, _note = thememod.load_text_color(path)
    assert pick == "#123456", "a refused save must not change the file"
    ok, _msg = thememod.save_text_color(None, path)
    assert not ok


def test_load_text_color_missing_file_is_no_pick(tmp_path):
    pick, note = thememod.load_text_color(tmp_path / "no-such.json")
    assert pick is None
    assert "follows the window" in note


def test_load_text_color_invalid_stored_pick_is_no_pick(tmp_path):
    path = tmp_path / "theme.json"
    path.write_text('{"text_color": "banana"}', encoding="utf-8")
    pick, note = thememod.load_text_color(path)
    assert pick is None
    assert "follows the window" in note
    path.write_text('{"text_color": 42}', encoding="utf-8")
    pick, _note = thememod.load_text_color(path)
    assert pick is None
    path.write_text("{not json", encoding="utf-8")
    pick, _note = thememod.load_text_color(path)
    assert pick is None


def test_reset_text_color_clears_the_pick(tmp_path):
    path = tmp_path / "theme.json"
    ok, _msg = thememod.save_text_color("#123456", path)
    assert ok
    ok, msg = thememod.reset_text_color(path)
    assert ok, msg
    pick, _note = thememod.load_text_color(path)
    assert pick is None
    # Resetting again, with nothing picked, still succeeds.
    ok, _msg = thememod.reset_text_color(path)
    assert ok


def test_window_and_text_saves_keep_each_other(tmp_path):
    # The two saves share one file: neither wipes the other's key.
    path = tmp_path / "theme.json"
    ok, _msg = thememod.save_theme("#dfe9f5", path)
    assert ok
    ok, _msg = thememod.save_text_color("#123456", path)
    assert ok
    color, _note = thememod.load_theme(path)
    assert color == "#dfe9f5"
    pick, _note = thememod.load_text_color(path)
    assert pick == "#123456"
    # Saving the window again keeps the text pick.
    ok, _msg = thememod.save_theme("#2b2f36", path)
    assert ok
    pick, _note = thememod.load_text_color(path)
    assert pick == "#123456"
    # Resetting the text keeps the window colour.
    ok, _msg = thememod.reset_text_color(path)
    assert ok
    color, _note = thememod.load_theme(path)
    assert color == "#2b2f36"


def test_effective_text_color_pick_wins_else_window(tmp_path):
    path = tmp_path / "theme.json"
    # No pick: the window decides.
    assert thememod.effective_text_color("#2b2f36", path) == "white"
    assert thememod.effective_text_color("#d9d9d9", path) == "black"
    # A pick wins whatever the window is.
    ok, _msg = thememod.save_text_color("#ff0000", path)
    assert ok
    assert thememod.effective_text_color("#2b2f36", path) == "#ff0000"
    assert thememod.effective_text_color("#d9d9d9", path) == "#ff0000"


# --- GUI: applying a colour recolours the whole window -----------

def test_apply_theme_changes_window_and_tabs():
    """Applying a colour changes the root window, the tab-frame
    style and the chat log — the whole window, not one page.
    The eye, the picture canvas and the swatches keep their
    own colours."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        from gui.app import WrenGui
        app = WrenGui(root)
        root.update_idletasks()
        # The Theme box is first on the Switches tab.
        assert app._theme_swatch is not None
        assert len(thememod.PRESETS) >= 2
        app._apply_theme("#123456")
        root.update_idletasks()
        assert root.cget("background") == "#123456"
        style = tk.ttk.Style()
        assert style.lookup("TFrame", "background") == "#123456"
        assert app.chat_log.cget("background") == "#123456"
        assert app._switches_canvas.cget("background") == "#123456"
        # The keepers kept their own colours.
        if app._eye is not None:
            assert app._eye.canvas.cget("background") != "#123456"
        # (V26: the Images tab and its white picture canvas are
        # gone — pictures live in chat now.)
        assert app._theme_swatch.cget("background") == "#123456"
        # Back to the default, and the window follows.
        app._apply_theme(thememod.PRESETS[0][1])
        root.update_idletasks()
        assert root.cget("background") == thememod.DEFAULT_COLOR
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_theme_and_text_colour_leave_the_avatar_alone(monkeypatch):
    """The avatar window never follows the theme: with the
    avatar showing, a window colour and a text colour change
    the rest of the window but the avatar frame and the panel
    canvas stay Void Black. With the avatar Off, the empty
    frame still follows the tab colour, by design — only the
    art backdrop is guarded. (Avatar colour guard, Nov 14
    2026.)"""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    from gui import switches_info
    from gui.avatar.wren_avatar import BG
    real = switches_info.read_switches()
    showing = dict(real)
    showing.update({"avatar": True, "avatar_size": "half",
                    "avatar_motion": True})
    monkeypatch.setattr(switches_info, "read_switches",
                        lambda: dict(showing))
    app = None
    try:
        root.withdraw()
        from gui.app import WrenGui
        app = WrenGui(root)
        root.update_idletasks()
        assert app._avatar_panel is not None
        assert app._avatar_frame.cget("background") == BG
        assert app._avatar_panel.canvas.cget("background") == BG
        # Lavender window + red text: the window follows, the
        # avatar does not.
        app._apply_theme("#e6dff2")
        app._apply_text_color("#ff0000")
        root.update_idletasks()
        assert root.cget("background") == "#e6dff2"
        assert app.chat_log.cget("foreground") == "#ff0000"
        assert app._avatar_frame.cget("background") == BG
        assert app._avatar_panel.canvas.cget("background") == BG
        if app._eye is not None:
            assert app._eye.canvas.cget("background") != "#e6dff2"
        # Avatar Off: the empty frame follows the tab colour
        # again, by design.
        showing.update({"avatar": False, "avatar_size": "off"})
        app._apply_avatar_layout()
        root.update_idletasks()
        assert app._avatar_frame.cget("background") == "#e6dff2"
    finally:
        try:
            if app is not None and app._avatar_panel is not None:
                app._avatar_panel.stop()
        except Exception:
            pass
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_theme_pick_and_reset_handlers():
    """The preset path and the reset path both save and apply,
    without a display picker in the way."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        from gui.app import WrenGui
        app = WrenGui(root)
        root.update_idletasks()
        app._theme_set("#dfe9f5")
        assert root.cget("background") == "#dfe9f5"
        assert "Soft blue" in app._theme_current_var.get()
        app._theme_reset()
        assert root.cget("background") == thememod.DEFAULT_COLOR
        assert "Default grey" in app._theme_current_var.get()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_text_color_applies_to_chat_log_and_input(tmp_path, monkeypatch):
    """The text-colour pick colours the chat log and the input
    row, and reset returns the text to following the window.
    The theme file is a tmp path, so the live file is never
    touched."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    monkeypatch.setattr(thememod, "THEME_FILE",
                        tmp_path / "theme.json")
    try:
        root.withdraw()
        from gui.app import WrenGui
        app = WrenGui(root)
        root.update_idletasks()
        # No pick saved: the text follows the window (the
        # default grey is light, so the text is black).
        assert app._text_color_pick is None
        assert app.chat_log.cget("foreground") == "black"
        # The Text colour box is built next to the window one.
        assert app._text_color_swatch is not None
        assert "follows the window" in \
            app._text_color_current_var.get()
        # Set a pick: the log and the input row take it.
        app._text_color_set("#123456")
        root.update_idletasks()
        assert app.chat_log.cget("foreground") == "#123456"
        style = tk.ttk.Style()
        assert style.lookup("Chat.TEntry", "foreground") == "#123456"
        assert style.lookup("Chat.TLabel", "foreground") == "#123456"
        assert "your pick" in app._text_color_current_var.get()
        # The pick survives a window-colour change.
        app._theme_set("#2b2f36")
        root.update_idletasks()
        assert app.chat_log.cget("foreground") == "#123456"
        # Reset: the pick clears and the text follows the dark
        # window again (white on dark).
        app._text_color_reset()
        root.update_idletasks()
        assert app._text_color_pick is None
        assert app.chat_log.cget("foreground") == "white"
        assert "follows the window" in \
            app._text_color_current_var.get()
        # Back to the default window, and the text is black again.
        app._theme_reset()
        root.update_idletasks()
        assert app.chat_log.cget("foreground") == "black"
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
