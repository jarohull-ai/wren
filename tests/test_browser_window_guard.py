"""WREN_NO_BROWSER_WINDOWS kill-switch for real launch paths.

Real launches (launcher=None) must refuse instead of opening windows
when the switch is set (autonomy runs, test suites). Fake-launcher
seams used by unit tests keep working regardless.
"""

from __future__ import annotations

import pytest

from tools import browser as br


def test_plain_launch_refused_when_windows_disabled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_NO_BROWSER_WINDOWS", "1")
    monkeypatch.setattr(br.shutil, "which", lambda cmd: "/usr/bin/chromium")
    called = []
    monkeypatch.setattr(br.subprocess, "Popen", lambda *a, **k: called.append(a))
    res = br._launch_plain_browser("chromium")
    assert res["ok"] is False and "disabled" in res["reason"]
    assert called == []


def test_installed_launch_refused_when_windows_disabled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_NO_BROWSER_WINDOWS", "1")
    monkeypatch.setattr(br, "_find_browser_exe", lambda name: "/usr/bin/chromium")
    called = []
    monkeypatch.setattr(br.subprocess, "Popen", lambda *a, **k: called.append(a))
    res = br.launch_installed_browser("chrome", wait_s=0)
    assert res["ok"] is False and "disabled" in res["reason"]
    assert called == []


def test_plain_launch_with_seam_still_runs_when_windows_disabled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_NO_BROWSER_WINDOWS", "1")
    monkeypatch.setattr(br.shutil, "which", lambda cmd: "/usr/bin/chromium")
    seen = []
    res = br._launch_plain_browser("chromium", launcher=lambda cmd: seen.append(cmd))
    assert res["ok"] is True and seen
