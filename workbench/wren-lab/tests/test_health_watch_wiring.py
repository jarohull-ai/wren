"""Tests for the health-watch wiring (Nov 14 sweep fix).

What this file proves:
  * a health finding speaks through the think tick — one
    thought, source "health watch", line + fix in the text —
    and only when something is actually wrong (a healthy
    machine stays quiet);
  * a finding beats a due curiosity (health sits before the
    picker, after the stream);
  * a failing health function never breaks the tick — the
    picker still runs;
  * with no health function wired, the tick behaves exactly
    as before;
  * the long-run tick records health findings in its output;
  * main.py's _health_findings helper is guarded (a failing
    watch reads as [], never a crash) and passes the real
    findings through;
  * the features file says how the watch is reached.

All file use is in temp dirs. The real health-watch state
file, the real switches file, and the real memory store are
never touched. Every example is invented — never real
personal data. Genderless language throughout.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import health_watch as hwmod  # noqa: E402
from tools import longrun as lrmod  # noqa: E402
from tools import think as thinkmod  # noqa: E402
import main as mainmod  # noqa: E402

NOW = 1762000000.0

FINDING = {"key": "backup_stale",
           "line": "Last backup was 2026-11-01 (13 days ago) — "
                   "no backup in 7 days.",
           "fix": "Run a backup now."}
FINDING2 = {"key": "disk_full",
            "line": "Disk nearly full — only 400 MB free.",
            "fix": "Free some space."}


def _thinker():
    return thinkmod.Thinker({"next_at": 0})


def _tick(thinker, health_fn, **kw):
    return thinker.tick(
        now=NOW, proactive={}, health_fn=health_fn,
        notebook_path=kw.pop("notebook_path", None),
        proactive_path=kw.pop("proactive_path", None),
        **kw)


def test_healthy_machine_stays_quiet(tmp_path):
    thinker = _thinker()
    thought = _tick(
        thinker, lambda: [],
        curiosities=[{"question": "Why do owls hoot?",
                      "topic": "owls", "status": "open"}],
        notebook_path=tmp_path / "thinker_notes.json",
        proactive_path=tmp_path / "proactive_state.json")
    # No health finding: the picker still runs, so the
    # curiosity speaks — the watch added nothing, and took
    # nothing away.
    assert thought is not None
    assert thought["source"] != "health watch"
    assert "owls" in thought["text"].lower()


def test_one_finding_speaks_with_line_and_fix(tmp_path):
    thinker = _thinker()
    thought = _tick(thinker, lambda: [FINDING],
                    notebook_path=tmp_path / "thinker_notes.json",
                    proactive_path=tmp_path / "proactive_state.json")
    assert thought is not None
    assert thought["source"] == "health watch"
    assert thought["topic"] == "health watch"
    assert thought["is_question"] is False
    assert "Last backup was 2026-11-01" in thought["text"]
    assert "Run a backup now." in thought["text"]
    # Spoken, so the tick's own content dedupe knows it.
    assert thought["text"] in thinker.last_spoken_texts


def test_two_findings_speak_as_one_thought(tmp_path):
    thinker = _thinker()
    thought = _tick(
        thinker, lambda: [FINDING, FINDING2],
        notebook_path=tmp_path / "thinker_notes.json",
        proactive_path=tmp_path / "proactive_state.json")
    assert thought is not None
    assert "Last backup was 2026-11-01" in thought["text"]
    assert "Disk nearly full" in thought["text"]


def test_finding_beats_a_due_curiosity(tmp_path):
    thinker = _thinker()
    thought = _tick(
        thinker, lambda: [FINDING],
        curiosities=[{"question": "Why do owls hoot?",
                      "topic": "owls", "status": "open"}],
        notebook_path=tmp_path / "thinker_notes.json",
        proactive_path=tmp_path / "proactive_state.json")
    assert thought is not None
    assert thought["source"] == "health watch"


def test_failing_health_fn_never_breaks_the_tick(tmp_path):
    def _boom():
        raise RuntimeError("disk check exploded")

    thinker = _thinker()
    thought = _tick(
        thinker, _boom,
        curiosities=[{"question": "Why do owls hoot?",
                      "topic": "owls", "status": "open"}],
        notebook_path=tmp_path / "thinker_notes.json",
        proactive_path=tmp_path / "proactive_state.json")
    assert thought is not None
    assert thought["source"] != "health watch"
    assert "owls" in thought["text"].lower()


def test_no_health_fn_is_the_old_behaviour(tmp_path):
    thinker = _thinker()
    thought = _tick(
        thinker, None,
        curiosities=[{"question": "Why do owls hoot?",
                      "topic": "owls", "status": "open"}],
        notebook_path=tmp_path / "thinker_notes.json",
        proactive_path=tmp_path / "proactive_state.json")
    assert thought is not None
    assert thought["source"] != "health watch"


def test_longrun_tick_records_a_health_finding(tmp_path):
    lr = lrmod.LongRun(
        state_path=tmp_path / "lr.json",
        activity_path=tmp_path / "activity.jsonl",
        journal_path=tmp_path / "journal.txt",
        switches={"longrun_autonomous": True})
    assert lr.enable()
    out = lr.tick(health_check_fn=lambda: [FINDING])
    assert "health:" in out
    assert "Last backup was 2026-11-01" in out


def test_longrun_tick_quiet_on_a_healthy_machine(tmp_path):
    lr = lrmod.LongRun(
        state_path=tmp_path / "lr.json",
        activity_path=tmp_path / "activity.jsonl",
        journal_path=tmp_path / "journal.txt",
        switches={"longrun_autonomous": True})
    assert lr.enable()
    out = lr.tick(health_check_fn=lambda: [])
    assert "health:" not in out


def test_main_health_findings_passes_findings_through(monkeypatch):
    monkeypatch.setattr(hwmod, "check_all",
                        lambda: [FINDING])
    assert mainmod._health_findings() == [FINDING]


def test_main_health_findings_never_raises(monkeypatch):
    def _boom():
        raise RuntimeError("watch exploded")

    monkeypatch.setattr(hwmod, "check_all", _boom)
    assert mainmod._health_findings() == []


def test_features_file_says_how_the_watch_is_reached():
    text = (BASE / "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    assert "wired into the thinker's tick" in text
    assert "long-run tick" in text
    assert "ONLY when something is wrong" in text
