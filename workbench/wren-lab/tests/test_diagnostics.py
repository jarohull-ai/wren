"""Tests for Diagnostics (Stage 4 S1: retrieval-only timing).

The timing item measures the retrieval legs alone — no brain —
so a slowdown can be blamed on retrieval or on the brain. The
numbers are machine-dependent, so the tests assert shape, not
speed.
"""

import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import diagnostics as diag


def test_check_all_has_retrieval_timing():
    items = diag.check_all()
    timing = [i for i in items if i["name"] == "Retrieval timing"]
    assert len(timing) == 1
    assert timing[0]["ok"], timing[0]["detail"]
    assert re.search(r"\d+\.\d ms", timing[0]["detail"]), timing[0]["detail"]


def test_retrieval_timing_names_its_probe_count_and_rows():
    items = diag.check_all()
    timing = [i for i in items if i["name"] == "Retrieval timing"][0]
    assert "median of 3 probes" in timing["detail"] \
        or "empty store" in timing["detail"], timing["detail"]


def test_slots_item_is_plain_words_not_a_dict_dump():
    items = diag.check_all()
    slot = [i for i in items if i["name"] == "Model slots"]
    assert len(slot) == 1
    detail = slot[0]["detail"]
    assert "Loaded now" in detail, detail
    assert not detail.lstrip().startswith("{"), detail
    assert "estimated resident RAM" in detail, detail


def test_daemon_item_is_green_when_not_earned_not_revoked(monkeypatch):
    # Not earned yet is the expected state, not a failure: the
    # item is green and names the earning record, and never
    # claims "Stopped" — this check cannot see whether the
    # GUI has a daemon thread running.
    from tools import daemon as daemonmod

    def _not_earned(base=None):
        return {"month_earned": False, "clean_runs": 0,
                "threshold": 30, "candidate": "morning-briefing",
                "registered": None, "days_since_registration": None,
                "revocation_done": False, "revoked": False,
                "reason": "The candidate 'morning-briefing' has "
                          "zero clean runs — the month has not "
                          "started."}

    monkeypatch.setattr(daemonmod, "earned_status", _not_earned)
    items = diag.check_all()
    daemon = [i for i in items if i["name"] == "Daemon (Tier C)"]
    assert len(daemon) == 1
    assert daemon[0]["ok"], daemon[0]["detail"]
    assert "Stopped" not in daemon[0]["detail"], daemon[0]["detail"]
    assert "Not earned yet" in daemon[0]["detail"], daemon[0]["detail"]


def test_daemon_item_is_red_when_revoked(monkeypatch):
    from tools import daemon as daemonmod

    def _revoked(base=None):
        return {"month_earned": False, "clean_runs": 0,
                "threshold": 30, "candidate": "morning-briefing",
                "registered": None, "days_since_registration": None,
                "revocation_done": True, "revoked": True,
                "reason": "The candidate 'morning-briefing' is "
                          "revoked."}

    monkeypatch.setattr(daemonmod, "earned_status", _revoked)
    items = diag.check_all()
    daemon = [i for i in items if i["name"] == "Daemon (Tier C)"]
    assert len(daemon) == 1
    assert not daemon[0]["ok"], daemon[0]["detail"]
    assert "revoked" in daemon[0]["detail"].lower(), daemon[0]["detail"]
    assert daemon[0]["fix"], daemon[0]
