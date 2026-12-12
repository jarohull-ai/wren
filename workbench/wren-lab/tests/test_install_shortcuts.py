"""Tests for the installer shortcuts (install.py, step 4a).

Bunny (Nov 17): "Once you run the installer is there a way to
make it have a shortcut that runs it on the desktop and start
menu on Windows and on Linux and on Mac?"

Windows: a Desktop shortcut (Wren.lnk) and a Start menu entry,
both pointing at the GUI launcher, made the way Windows
installers do it (WScript.Shell COM via PowerShell, no new
dependency). The sandbox is Linux, so the Windows branch is
tested by unit-testing the command and path construction — what
would be written, where — and live proof on a real Windows
install is device-gated. Linux is tested for real: a .desktop
file is written to a temp HOME and read back. Mac: nothing is
installed — there is no Mac build of Wren PC yet.

A shortcut failure is a warning, never a failed install: every
branch here is pinned to never raise.
"""

import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import install as installmod


# ----------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------

def _messages(capsys):
    return capsys.readouterr().out


def _make_zip_tree(base):
    """A zip-edition install folder: wren_gui.py exists."""
    (base / "wren_gui.py").write_text("# gui\n")
    (base / "main.py").write_text("# main\n")
    (base / "run-wren-gui.bat").write_text("gui bat\n")
    (base / "run-wren-gui.sh").write_text("gui sh\n")


def _make_single_file_tree(base):
    """A single-file edition folder: wren.py only, no wren_gui.py."""
    (base / "wren.py").write_text("# wren\n")


def _ok_run(calls):
    def run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0)
    return run


# ----------------------------------------------------------------
# Which file the shortcut points at
# ----------------------------------------------------------------

def test_gui_target_zip_edition_points_at_gui_launcher(tmp_path):
    _make_zip_tree(tmp_path)
    assert installmod._gui_shortcut_target(tmp_path, os_name="nt") == \
        tmp_path / "run-wren-gui.bat"
    assert installmod._gui_shortcut_target(tmp_path, os_name="posix") == \
        tmp_path / "run-wren-gui.sh"


def test_gui_target_single_file_edition_points_at_wren_py(tmp_path):
    _make_single_file_tree(tmp_path)
    assert installmod._gui_shortcut_target(tmp_path, os_name="nt") == \
        tmp_path / "wren.py"
    assert installmod._gui_shortcut_target(tmp_path, os_name="posix") == \
        tmp_path / "wren.py"


def test_single_file_detection_needs_wren_py_without_gui(tmp_path):
    _make_zip_tree(tmp_path)
    assert not installmod._is_single_file_edition(tmp_path)
    (tmp_path / "wren.py").write_text("# wren\n")
    # wren_gui.py still there: not the single-file edition.
    assert not installmod._is_single_file_edition(tmp_path)


# ----------------------------------------------------------------
# The Linux .desktop file
# ----------------------------------------------------------------

def test_desktop_file_text_has_the_launcher_and_no_dangling_icon(tmp_path):
    _make_zip_tree(tmp_path)
    text = installmod._desktop_file_text(tmp_path / "run-wren-gui.sh")
    assert "Name=Wren" in text
    assert f"Exec={tmp_path / 'run-wren-gui.sh'}" in text
    assert "Type=Application" in text
    assert "Terminal=false" in text
    # No icon file in the tree: no Icon line at all, never a
    # dangling path.
    assert "Icon=" not in text


def test_desktop_file_text_icon_line_only_when_icon_exists(tmp_path):
    _make_zip_tree(tmp_path)
    assert installmod._find_icon(tmp_path) is None
    icon = tmp_path / "wren.png"
    icon.write_bytes(b"\x89PNG fake")
    assert installmod._find_icon(tmp_path) == icon
    text = installmod._desktop_file_text(tmp_path / "run-wren-gui.sh",
                                         icon=icon)
    assert f"Icon={icon}" in text


def test_linux_writes_both_desktop_files_and_they_point_at_gui(tmp_path,
                                                                capsys):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    install_dir.mkdir()
    _make_zip_tree(install_dir)
    done = installmod._install_shortcuts(install_dir, os_name="posix",
                                         platform="linux", home=home,
                                         environ={})
    app_file = home / ".local" / "share" / "applications" / "wren.desktop"
    desk_file = home / "Desktop" / "Wren.desktop"
    assert app_file.is_file()
    assert desk_file.is_file()
    for path in (app_file, desk_file):
        text = path.read_text()
        assert f"Exec={install_dir / 'run-wren-gui.sh'}" in text
        assert "Name=Wren" in text
        assert "Icon=" not in text
    # The Desktop copy is executable, which is what desktops
    # require to offer it as a launcher.
    assert desk_file.stat().st_mode & 0o111
    out = _messages(capsys)
    assert str(app_file) in out
    assert str(desk_file) in out
    assert done["applications"] == str(app_file)
    assert done["Desktop shortcut"] == str(desk_file)


def test_linux_rerun_overwrites_in_place_no_duplicates(tmp_path):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    install_dir.mkdir()
    _make_zip_tree(install_dir)
    kwargs = dict(os_name="posix", platform="linux", home=home, environ={})
    installmod._install_shortcuts(install_dir, **kwargs)
    desk_file = home / "Desktop" / "Wren.desktop"
    desk_file.write_text("stale junk\n")
    installmod._install_shortcuts(install_dir, **kwargs)
    assert "stale junk" not in desk_file.read_text()
    assert "Name=Wren" in desk_file.read_text()
    assert len(list((home / "Desktop").glob("*.desktop"))) == 1
    apps = home / ".local" / "share" / "applications"
    assert len(list(apps.glob("*.desktop"))) == 1


def test_linux_no_desktop_folder_skips_desktop_copy_plainly(tmp_path,
                                                             capsys):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    home.mkdir()  # No Desktop folder at all.
    install_dir.mkdir()
    _make_zip_tree(install_dir)
    done = installmod._install_shortcuts(install_dir, os_name="posix",
                                         platform="linux", home=home,
                                         environ={})
    assert (home / ".local" / "share" / "applications"
            / "wren.desktop").is_file()
    assert not (home / "Desktop").exists()
    out = _messages(capsys)
    assert "no Desktop folder" in out
    assert "skipped" in out.lower()
    assert done["Desktop shortcut"].startswith("skipped")


def test_linux_single_file_exec_points_at_wren_py(tmp_path):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    home.mkdir()
    install_dir.mkdir()
    _make_single_file_tree(install_dir)
    installmod._install_shortcuts(install_dir, os_name="posix",
                                  platform="linux", home=home, environ={})
    text = (home / ".local" / "share" / "applications"
            / "wren.desktop").read_text()
    assert f"Exec={install_dir / 'wren.py'}" in text


def test_linux_write_failure_is_a_warning_not_a_crash(tmp_path, capsys):
    # applications dir is a file, not a folder: the write cannot
    # happen, and the install must still carry on.
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    apps = home / ".local" / "share" / "applications"
    apps.parent.mkdir(parents=True)
    apps.write_text("in the way\n")
    install_dir.mkdir()
    _make_zip_tree(install_dir)
    done = installmod._install_shortcuts(install_dir, os_name="posix",
                                         platform="linux", home=home,
                                         environ={})
    assert done["applications"].startswith("failed")
    assert "still fine" in _messages(capsys)


# ----------------------------------------------------------------
# Windows: command and path construction only — the sandbox is
# Linux, so no live .lnk is ever created here. Live proof needs
# a real Windows install (device-gated).
# ----------------------------------------------------------------

def test_windows_shortcut_command_is_wscript_shell_pointing_at_gui(tmp_path):
    _make_zip_tree(tmp_path)
    lnk = tmp_path / "Desktop" / "Wren.lnk"
    cmd = installmod._windows_shortcut_command(
        lnk, tmp_path / "run-wren-gui.bat", tmp_path)
    assert cmd[0] == "powershell"
    script = cmd[-1]
    assert "WScript.Shell" in script
    assert "CreateShortcut" in script
    assert str(lnk) in script
    assert str(tmp_path / "run-wren-gui.bat") in script
    assert str(tmp_path) in script  # WorkingDirectory: the install folder


def test_windows_shortcut_command_quotes_paths_with_spaces():
    lnk = Path("C:/Users/Jane Smith/Desktop/Wren.lnk")
    target = Path("C:/Users/Jane Smith/Wren/run-wren-gui.bat")
    cmd = installmod._windows_shortcut_command(lnk, target, target.parent)
    script = cmd[-1]
    assert "'C:/Users/Jane Smith/Desktop/Wren.lnk'" in script
    assert "'C:/Users/Jane Smith/Wren/run-wren-gui.bat'" in script


def test_windows_creates_desktop_and_start_menu_shortcuts(tmp_path, capsys):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    desktop = home / "Desktop"
    programs = (home / "AppData" / "Roaming" / "Microsoft" / "Windows"
                / "Start Menu" / "Programs")
    desktop.mkdir(parents=True)
    programs.mkdir(parents=True)
    install_dir.mkdir()
    _make_zip_tree(install_dir)
    calls = []
    done = installmod._install_shortcuts(
        install_dir, os_name="nt", platform="win32", home=home,
        run=_ok_run(calls), environ={})
    assert len(calls) == 2
    scripts = [c[-1] for c in calls]
    assert any(str(desktop / "Wren.lnk") in s for s in scripts)
    assert any(str(programs / "Wren.lnk") in s for s in scripts)
    assert all(str(install_dir / "run-wren-gui.bat") in s for s in scripts)
    assert all("WScript.Shell" in s for s in scripts)
    out = _messages(capsys)
    assert str(desktop / "Wren.lnk") in out
    assert str(programs / "Wren.lnk") in out
    assert done["Desktop shortcut"] == str(desktop / "Wren.lnk")
    assert done["Start menu entry"] == str(programs / "Wren.lnk")


def test_windows_single_file_shortcut_points_at_wren_py(tmp_path):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    install_dir.mkdir()
    _make_single_file_tree(install_dir)
    calls = []
    installmod._install_shortcuts(
        install_dir, os_name="nt", platform="win32", home=home,
        run=_ok_run(calls), environ={})
    assert len(calls) == 1  # No Start Menu folder here: skipped.
    assert str(install_dir / "wren.py") in calls[0][-1]


def test_windows_missing_folders_are_skipped_plainly(tmp_path, capsys):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    home.mkdir()
    install_dir.mkdir()
    _make_zip_tree(install_dir)
    calls = []
    done = installmod._install_shortcuts(
        install_dir, os_name="nt", platform="win32", home=home,
        run=_ok_run(calls), environ={})
    assert calls == []
    out = _messages(capsys)
    assert "no " in out and "folder" in out
    assert done["Desktop shortcut"].startswith("skipped")
    assert done["Start menu entry"].startswith("skipped")


def test_windows_powershell_failure_is_a_warning_not_a_crash(tmp_path,
                                                              capsys):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    install_dir.mkdir()
    _make_zip_tree(install_dir)

    def failing_run(cmd, **kwargs):
        return SimpleNamespace(returncode=1)

    done = installmod._install_shortcuts(
        install_dir, os_name="nt", platform="win32", home=home,
        run=failing_run, environ={})
    assert done["Desktop shortcut"].startswith("failed")
    assert "still fine" in _messages(capsys)


# ----------------------------------------------------------------
# Mac: nothing. There is no Mac build of Wren PC yet.
# ----------------------------------------------------------------

def test_mac_installs_nothing_and_says_so_plainly(tmp_path, capsys):
    install_dir = tmp_path / "wren"
    home = tmp_path / "home"
    home.mkdir()
    install_dir.mkdir()
    _make_zip_tree(install_dir)
    done = installmod._install_shortcuts(install_dir, os_name="posix",
                                         platform="darwin", home=home,
                                         environ={})
    assert list(home.rglob("*")) == []
    assert "no Mac build" in _messages(capsys)
    assert done["mac"].startswith("skipped")
