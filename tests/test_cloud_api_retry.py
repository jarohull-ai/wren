"""Tests for the 429 retry wrapper in tools/cloud_api.py (no network)."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import cloud_api


def _fake_time(sleeps):
    return types.SimpleNamespace(sleep=lambda s: sleeps.append(s))


def test_generate_retries_once_on_429(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}
    sleeps = []

    def fake_once(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"ok": False, "error": "gemini API HTTP 429: Please retry in 22.090311099s.."}
        return {"ok": True, "text": "OK"}

    monkeypatch.setattr(cloud_api, "_generate_once", fake_once)
    monkeypatch.setattr(cloud_api, "time", _fake_time(sleeps))
    r = cloud_api.generate("api:gemini:gemini-3.5-flash-lite", "hi")
    assert r["ok"] and r["text"] == "OK"
    assert calls["n"] == 2
    assert sleeps and sleeps[0] >= 23


def test_generate_no_retry_on_other_errors(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def fake_once(*args, **kwargs):
        calls["n"] += 1
        return {"ok": False, "error": "gemini API HTTP 404: not found"}

    monkeypatch.setattr(cloud_api, "_generate_once", fake_once)
    monkeypatch.setattr(cloud_api, "time", _fake_time([]))
    r = cloud_api.generate("api:gemini:gemini-3.5-flash-lite", "hi")
    assert not r["ok"] and calls["n"] == 1
