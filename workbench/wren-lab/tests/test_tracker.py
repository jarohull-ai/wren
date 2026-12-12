"""Tests for the project tracker (tools/tracker.py, CLI `tracker`,
GUI Projects tab deadline display).

Everything here uses tmp dirs: no test writes into the tree's
self/ or projects/.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import tracker as trackmod


def _project(tmp_path, name="shelf"):
    proj = tmp_path / name
    proj.mkdir(parents=True)
    return proj


def _seed(tmp_path, name, lines):
    proj = _project(tmp_path, name)
    (proj / "deadlines.md").write_text("\n".join(lines) + "\n",
                                       encoding="utf-8")
    return proj


# --- Parsing ---------------------------------------------------------

def test_parse_open_done_and_notes(tmp_path):
    _seed(tmp_path, "shelf", [
        "# Shelf deadlines",
        "- [ ] 2026-11-20: finish the shelf",
        "- [x] 2026-11-15: order the wood (done 2026-11-14: done by hand)",
        "a plain note",
    ])
    parsed = trackmod.parse_deadlines(tmp_path / "shelf" / "deadlines.md")
    assert [d["text"] for d in parsed["deadlines"]] == [
        "finish the shelf", "order the wood"]
    assert [d["done"] for d in parsed["deadlines"]] == [False, True]
    assert parsed["deadlines"][1]["note"] == "done by hand"
    assert parsed["deadlines"][1]["done_date"] == "2026-11-14"
    assert parsed["other_lines"] == ["# Shelf deadlines", "a plain note"]
    assert parsed["malformed"] == []


def test_parse_malformed_kept_not_dropped(tmp_path):
    _seed(tmp_path, "shelf", [
        "- [ ] 2026-11-20: a real deadline",
        "- [ ] not-a-date: no date at all",
        "- [ ] 2026-02-30: February has no 30th",
        "- [ ] 2026-11-20:",
        "- [] 2026-11-20: broken marker",
    ])
    parsed = trackmod.parse_deadlines(tmp_path / "shelf" / "deadlines.md")
    assert [d["text"] for d in parsed["deadlines"]] == ["a real deadline"]
    assert len(parsed["malformed"]) == 4
    # Malformed lines survive a write-back.
    ok, _msg = trackmod.write_deadlines(
        tmp_path / "shelf" / "deadlines.md", parsed)
    assert ok
    text = (tmp_path / "shelf" / "deadlines.md").read_text(encoding="utf-8")
    assert "not-a-date" in text and "2026-02-30" in text


def test_missing_file_is_empty_not_error(tmp_path):
    parsed = trackmod.parse_deadlines(tmp_path / "shelf" / "deadlines.md")
    assert parsed == {"deadlines": [], "other_lines": [], "malformed": []}


# --- Adding ----------------------------------------------------------

def test_add_deadline_validates_date_and_text(tmp_path):
    proj = _project(tmp_path)
    ok, _msg, _p = trackmod.add_deadline(proj, "2026-11-20",
                                         "finish the shelf")
    assert ok
    ok, msg, _p = trackmod.add_deadline(proj, "next Friday",
                                        "finish the shelf")
    assert not ok and "YYYY-MM-DD" in msg
    ok, _msg, _p = trackmod.add_deadline(proj, "2026-02-30",
                                         "impossible day")
    assert not ok
    ok, msg, _p = trackmod.add_deadline(proj, "2026-11-20", "   ")
    assert not ok and "empty" in msg
    parsed = trackmod.parse_deadlines(proj / "deadlines.md")
    assert len(parsed["deadlines"]) == 1


def test_add_deadline_by_slug_and_past_date_allowed(tmp_path):
    ok, _msg, _p = trackmod.add_deadline("shelf", "2026-11-01",
                                         "already late one",
                                         projects_dir=tmp_path)
    assert ok
    listed = trackmod.list_deadlines("shelf", tmp_path)
    assert listed[0]["date"] == "2026-11-01"


def test_mark_done_and_reopen_keep_the_row(tmp_path):
    proj = _seed(tmp_path, "shelf", [
        "- [ ] 2026-11-20: finish the shelf"])
    ok, _msg, parsed = trackmod.mark_deadline_done(
        proj, 0, "done by hand", today="2026-11-19")
    assert ok and parsed["deadlines"][0]["done"]
    assert parsed["deadlines"][0]["done_date"] == "2026-11-19"
    ok, _msg, parsed = trackmod.mark_deadline_open(proj, 0)
    assert ok and not parsed["deadlines"][0]["done"]
    ok, msg, _p = trackmod.mark_deadline_done(proj, 5)
    assert not ok and "not on the list" in msg


# --- Due lists ---------------------------------------------------------

def _seed_three(tmp_path):
    _seed(tmp_path, "shelf", [
        "- [ ] 2026-11-05: overdue one",
        "- [ ] 2026-11-08: due today one",
        "- [ ] 2026-11-10: soon one",
        "- [ ] 2026-12-01: far one",
        "- [x] 2026-11-05: done overdue one",
    ])
    _seed(tmp_path, "box", [
        "- [ ] 2026-11-08: other project due today",
    ])


def test_due_today_only_today_open(tmp_path):
    _seed_three(tmp_path)
    got = trackmod.due_today(tmp_path, today="2026-11-08")
    assert sorted(d["text"] for d in got) == [
        "due today one", "other project due today"]


def test_overdue_never_dropped_and_done_excluded(tmp_path):
    _seed_three(tmp_path)
    got = trackmod.overdue(tmp_path, today="2026-11-08")
    assert [d["text"] for d in got] == ["overdue one"]
    assert got[0]["days_overdue"] == 3
    # Done deadlines never show up as overdue.
    assert all(not d["done"] for d in got)


def test_due_soon_includes_today_and_span(tmp_path):
    _seed_three(tmp_path)
    got = trackmod.due_soon(2, tmp_path, today="2026-11-08")
    assert sorted(d["text"] for d in got) == [
        "due today one", "other project due today", "soon one"]
    assert sorted(d["days_left"] for d in got) == [0, 0, 2]
    assert sorted(d["text"] for d in trackmod.due_soon(
        0, tmp_path, today="2026-11-08")) == sorted(
        d["text"] for d in trackmod.due_today(tmp_path,
                                             today="2026-11-08"))


def test_list_all_sorted_and_empty_projects_dir(tmp_path):
    _seed_three(tmp_path)
    all_d = trackmod.list_all_deadlines(tmp_path)
    assert [d["date"] for d in all_d] == [
        "2026-11-05", "2026-11-05", "2026-11-08", "2026-11-08",
        "2026-11-10", "2026-12-01"]
    assert trackmod.list_all_deadlines(tmp_path / "nope") == []
    assert trackmod.due_today(tmp_path / "nope", today="2026-11-08") == []


# --- Reminders --------------------------------------------------------

def test_reminders_combine_and_word_plainly(tmp_path):
    _seed_three(tmp_path)
    res = trackmod.reminders(tmp_path, today="2026-11-08")
    assert res["ok"] and res["blocked"] is None
    assert [i["status"] for i in res["items"]] == [
        "overdue", "due_today", "due_today", "due_soon"]
    assert res["lines"][0].startswith("Overdue — shelf: overdue one")
    assert "was due 2026-11-05, 3 days ago" in res["lines"][0]
    assert res["lines"][1].startswith("Due today —")
    assert "in 2 days" in res["lines"][3]
    assert "Due in 2 days (2026-11-10)" in res["lines"][3]


def test_reminders_empty_when_nothing_due(tmp_path):
    _seed(tmp_path, "shelf", ["- [ ] 2026-12-01: far one"])
    res = trackmod.reminders(tmp_path, today="2026-11-08")
    assert res["ok"] and res["items"] == [] and res["lines"] == []
    assert trackmod.format_due([]) == \
        "Nothing is due — no deadlines are coming up."


def test_reminders_blocked_by_master_off(tmp_path):
    _seed_three(tmp_path)
    sw = tmp_path / "switches.json"
    sw.write_text('{"master": false}', encoding="utf-8")
    res = trackmod.reminders(tmp_path, today="2026-11-08",
                             switches_path=str(sw))
    assert not res["ok"] and "Master switch" in res["blocked"]


def test_reminders_switch_off_blocks_when_present(tmp_path):
    _seed_three(tmp_path)
    sw = tmp_path / "switches.json"
    sw.write_text('{"master": true, "reminders": false}',
                  encoding="utf-8")
    res = trackmod.reminders(tmp_path, today="2026-11-08",
                             switches_path=str(sw))
    assert not res["ok"] and "Reminders are off" in res["blocked"]
    # A missing switches file (or a missing key) reads as on.
    res = trackmod.reminders(tmp_path, today="2026-11-08",
                             switches_path=str(tmp_path / "nope.json"))
    assert res["ok"] and res["items"]
