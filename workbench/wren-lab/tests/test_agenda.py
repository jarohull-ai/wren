"""Tests for Stage 5 S0: the agenda (tools/agenda.py).

Propose-only, by decision: Wren proposes items; nothing on
the list runs itself, nothing is accepted without the owner,
and an item only becomes work when it graduates to a job
type. All paths take a tmp base — no test touches the real
self/agenda.md.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import agenda as ag
from tools import interests as _int
from tools import longrun as _lr
from tools import research_loop as _rl


def _seed_open_loops(base):
    """One open research question, one due follow-up, one
    queued long-run task — the three sources the tick reads."""
    _rl.add_question("Why do birds sing at dawn?", base=base)
    _int.add_interest(
        "the garden", "How is the garden doing?", "owner turn",
        kind="follow_up", due="2026-11-01",
        path=Path(base) / "self" / "interests.json")
    loop = _lr.LongRun(state_path=Path(base) / "self" / "longrun.json")
    loop.queue_list(["water the tomatoes"], source="owner")


def test_add_needs_a_source(tmp_path):
    base = tmp_path
    assert not ag.add_item("Look into: birds", "", base=base)["ok"]
    assert not ag.add_item("Look into: birds", "   ", base=base)["ok"]
    assert not ag.add_item("", "owner", base=base)["ok"]
    assert ag.load_items(base) == []


def test_add_dedupes_and_round_trips(tmp_path):
    base = tmp_path
    r1 = ag.add_item("Look into: birds", "owner", base=base)
    assert r1["ok"] and r1["item"]["id"] == 1
    r2 = ag.add_item("Look into:  birds", "owner", base=base)
    assert r2["ok"] and r2["item"]["id"] == 1
    assert r2["reason"] == "That is already on the list."
    items = ag.load_items(base)
    assert len(items) == 1 and items[0]["status"] == "proposed"
    text = (Path(base) / "self" / "agenda.md").read_text()
    assert "Look into: birds" in text and "[ ] 1" in text


def test_tick_proposes_from_open_loops_and_nothing_else(tmp_path):
    base = tmp_path
    _seed_open_loops(base)
    r = ag.propose_from_open_loops(base=base, today="2026-11-12")
    assert len(r["proposed"]) == 3
    items = ag.load_items(base)
    assert len(items) == 3
    # Propose-only: everything stays proposed — the tick
    # never accepts, never graduates, never executes.
    assert all(i["status"] == "proposed" for i in items)
    texts = [i["text"] for i in items]
    assert any("Why do birds sing at dawn?" in t for t in texts)
    assert any("Follow up: the garden" in t for t in texts)
    assert any("Queued task: water the tomatoes" in t for t in texts)
    sources = {i["source"] for i in items}
    assert sources == {"self-review tick: still-don't-know",
                       "self-review tick: due follow-up",
                       "self-review tick: long-run queue"}


def test_tick_dedupes_second_run(tmp_path):
    base = tmp_path
    _seed_open_loops(base)
    first = ag.propose_from_open_loops(base=base, today="2026-11-12")
    assert len(first["proposed"]) == 3
    second = ag.propose_from_open_loops(base=base, today="2026-11-12")
    assert second["proposed"] == []
    assert "already on the list" in second["reason"]
    assert len(ag.load_items(base)) == 3


def test_tick_with_nothing_open_proposes_nothing(tmp_path):
    base = tmp_path
    r = ag.propose_from_open_loops(base=base, today="2026-11-12")
    assert r["proposed"] == []
    assert ag.load_items(base) == []


def test_tick_proposes(tmp_path):
    base = tmp_path
    _seed_open_loops(base)
    r = ag.propose_from_open_loops(
        base=base, switches={"master": True}, today="2026-11-12")
    assert r["proposed"] != []


def test_master_off_kills_the_tick(tmp_path):
    base = tmp_path
    _seed_open_loops(base)
    r = ag.propose_from_open_loops(
        base=base, switches={"master": False}, today="2026-11-12")
    assert r["proposed"] == []
    assert "Master" in r["reason"]
    assert ag.load_items(base) == []


def test_accept_done_graduate(tmp_path):
    base = tmp_path
    ag.add_item("Look into: birds", "owner", base=base)
    ag.add_item("Follow up: the garden", "owner", base=base)
    ok = ag.accept_item(1, base=base)
    assert ok["ok"] and ok["item"]["status"] == "accepted"
    ok = ag.done_item(1, base=base)
    assert ok["ok"] and ok["item"]["status"] == "done"
    ok = ag.graduate_item(2, "morning-briefing", base=base)
    assert ok["ok"] and ok["item"]["status"] == "graduated"
    assert ok["item"]["job_type"] == "morning-briefing"
    text = ag.list_text(base)
    assert "-> morning-briefing" in text
    # Unknown id, and graduating without a job type, refuse plainly.
    assert not ag.accept_item(99, base=base)["ok"]
    assert not ag.graduate_item(2, "", base=base)["ok"]


def test_no_cap_on_items(tmp_path):
    base = tmp_path
    for n in range(30):
        r = ag.add_item("Item %d" % n, "owner", base=base)
        assert r["ok"], r
    assert len(ag.load_items(base)) == 30


def test_source_with_parentheses_round_trips(tmp_path):
    # A source like "owner (CLI)" carries its own parens —
    # the file line must load back with the text and the
    # source whole, not the "(from: ...)" stuck to the text
    # and re-saved as a doubled "(from: )".
    base = tmp_path
    ag.add_item("buy more coffee beans", "owner (CLI)", base=base)
    ag.graduate_item(1, "morning-briefing", base=base)
    items = ag.load_items(base)
    assert len(items) == 1
    assert items[0]["text"] == "buy more coffee beans"
    assert items[0]["source"] == "owner (CLI)"
    assert items[0]["job_type"] == "morning-briefing"
    text = ag.list_text(base)
    assert text.count("(from:") == 1
    assert "(from: )" not in text


def test_corrupt_file_is_empty_list(tmp_path):
    (Path(tmp_path) / "self").mkdir()
    (Path(tmp_path) / "self" / "agenda.md").write_text(
        "not an agenda at all\n- [ ] no id here\n")
    assert ag.load_items(tmp_path) == []
    assert "empty" in ag.list_text(tmp_path)
