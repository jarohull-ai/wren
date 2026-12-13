"""Tests for pacing + 429 retries in tools/cloud_api.py (no network)."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import cloud_api


class FakeClock:
    """time stand-in: sleep() records and advances monotonic()."""

    def __init__(self):
        self.t = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


@pytest.fixture(autouse=True)
def _reset_pacing(monkeypatch: pytest.MonkeyPatch):
    cloud_api._last_call_at.clear()
    cloud_api._cooldown_until.clear()
    monkeypatch.setattr(cloud_api, "MIN_INTERVAL_S", 0.0)
    yield
    cloud_api._last_call_at.clear()
    cloud_api._cooldown_until.clear()


def _install_clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    clock = FakeClock()
    monkeypatch.setattr(cloud_api, "time", clock)
    return clock


def test_generate_retries_on_429_then_ok(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def fake_once(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"ok": False, "error": "gemini API HTTP 429: Please retry in 22.090311099s.."}
        return {"ok": True, "text": "OK"}

    monkeypatch.setattr(cloud_api, "_generate_once", fake_once)
    clock = _install_clock(monkeypatch)
    r = cloud_api.generate("api:gemini:gemini-3.5-flash-lite", "hi")
    assert r["ok"] and r["text"] == "OK"
    assert calls["n"] == 2
    assert clock.sleeps and clock.sleeps[0] >= 23


def test_generate_twice_limited_then_ok(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def fake_once(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:
            return {"ok": False, "error": "gemini API HTTP 429: retry in 2s"}
        return {"ok": True, "text": "OK"}

    monkeypatch.setattr(cloud_api, "_generate_once", fake_once)
    _install_clock(monkeypatch)
    r = cloud_api.generate("api:gemini:gemini-3.5-flash-lite", "hi")
    assert r["ok"] and calls["n"] == 3


def test_generate_still_limited_returns_friendly_message(monkeypatch: pytest.MonkeyPatch):
    def fake_once(*args, **kwargs):
        return {"ok": False, "error": "generativelanguage.googleapis.com quota exceeded 429"}

    monkeypatch.setattr(cloud_api, "_generate_once", fake_once)
    _install_clock(monkeypatch)
    r = cloud_api.generate("api:gemini:gemini-3.5-flash-lite", "hi")
    assert not r["ok"]
    assert r["error_kind"] == "rate_limit"
    # owner-facing text is plain Polish, never the raw provider dump
    assert "limit zapytań" in r["user_message"]
    assert "generativelanguage" not in r["user_message"]


def test_generate_no_retry_on_other_errors(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def fake_once(*args, **kwargs):
        calls["n"] += 1
        return {"ok": False, "error": "gemini API HTTP 404: not found"}

    monkeypatch.setattr(cloud_api, "_generate_once", fake_once)
    _install_clock(monkeypatch)
    r = cloud_api.generate("api:gemini:gemini-3.5-flash-lite", "hi")
    assert not r["ok"] and calls["n"] == 1
    assert "error_kind" not in r


def test_pacing_waits_between_call_starts(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cloud_api, "MIN_INTERVAL_S", 5.0)
    monkeypatch.setattr(cloud_api, "_generate_once",
                        lambda *a, **k: {"ok": True, "text": "OK"})
    clock = _install_clock(monkeypatch)
    spec = "api:gemini:gemini-3.5-flash-lite"
    assert cloud_api.generate(spec, "one")["ok"]
    assert clock.sleeps == []  # first call goes immediately
    assert cloud_api.generate(spec, "two")["ok"]
    assert clock.sleeps and clock.sleeps[0] >= 5.0


def test_note_rate_limit_sets_cooldown(monkeypatch: pytest.MonkeyPatch):
    clock = _install_clock(monkeypatch)
    delay = cloud_api.note_rate_limit("429 retry in 10s")
    assert delay >= 11
    assert cloud_api.cooldown_remaining() >= 11
    assert cloud_api.cooldown_remaining("api:gemini:x") >= 11
    clock.t += 1000.0
    assert cloud_api.cooldown_remaining() == 0
