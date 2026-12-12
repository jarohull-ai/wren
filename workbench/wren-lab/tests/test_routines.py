"""Tests for Stage 4 S2: routine packs (tools/routines.py).

A pack is data, not machinery: a named checklist the owner
can edit, started with one tap, never auto-added. Starting
a pack opens a dated run — it does not run anything by
itself. All paths take a tmp base — no test touches the real
self/routine_packs/.
"""

import json
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import routines


def _base(tmp_path):
    return tmp_path


def test_five_default_packs_exist_and_never_overwrite(tmp_path):
    base = _base(tmp_path)
    present = routines.ensure_default_packs(base=base)
    assert sorted(present) == sorted(routines.DEFAULT_PACKS)
    assert len(routines.list_packs(base=base)) == 5
    # An owner edit sticks: ensure_default_packs never
    # overwrites an existing file.
    path = (base / "self" / "routine_packs"
            / "morning-routine.json")
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["steps"] = [{"text": "Feed the cat first"}]
    path.write_text(json.dumps(edited), encoding="utf-8")
    routines.ensure_default_packs(base=base)
    again = json.loads(path.read_text(encoding="utf-8"))
    assert again["steps"] == [{"text": "Feed the cat first"}]


def test_each_pack_starts_with_the_right_steps_in_order(tmp_path):
    base = _base(tmp_path)
    routines.ensure_default_packs(base=base)
    for slug, pack in routines.DEFAULT_PACKS.items():
        ok, run = routines.start_pack(
            slug, base=base, now=datetime(2026, 11, 12, 8, 0))
        assert ok, run
        assert run["pack"] == slug
        assert [s["text"] for s in run["steps"]] == [
            s["text"] for s in pack["steps"]]
        assert all(s["status"] == "open" for s in run["steps"])
        assert run["id"] == "%s-2026-11-12-0800" % slug


def test_nothing_auto_adds_a_pack(tmp_path):
    base = _base(tmp_path)
    routines.ensure_default_packs(base=base)
    before = routines.list_packs(base=base)
    for slug in routines.DEFAULT_PACKS:
        routines.start_pack(slug, base=base,
                            now=datetime(2026, 11, 12, 8, 0))
    after = routines.list_packs(base=base)
    assert before == after
    assert len(after) == 5


def test_mark_step_done_skipped_open_and_refusals(tmp_path):
    base = _base(tmp_path)
    routines.ensure_default_packs(base=base)
    ok, run = routines.start_pack(
        "weekly-shop", base=base, now=datetime(2026, 11, 12, 8, 0))
    assert ok
    run_id = run["id"]
    ok, msg = routines.mark_step(run_id, 0, "done", base=base)
    assert ok
    ok, msg = routines.mark_step(run_id, 1, "skipped", "already have it",
                                 base=base)
    assert ok
    loaded = routines.load_run(run_id, base=base)
    assert loaded["steps"][0]["status"] == "done"
    assert loaded["steps"][1]["status"] == "skipped"
    assert loaded["steps"][1]["note"] == "already have it"
    # Out of range, bad status, and unknown run are refused.
    assert not routines.mark_step(run_id, 99, "done", base=base)[0]
    assert not routines.mark_step(run_id, 0, "finished", base=base)[0]
    assert not routines.mark_step("no-such-run", 0, "done", base=base)[0]


def test_render_pack_and_run_are_plain_words(tmp_path):
    base = _base(tmp_path)
    routines.ensure_default_packs(base=base)
    pack = routines.load_pack("morning-routine", base=base)
    text = routines.render_pack(pack)
    assert "Morning routine" in text
    assert "1. Read the morning briefing" in text
    assert "briefing brief" in text
    ok, run = routines.start_pack(
        "morning-routine", base=base,
        now=datetime(2026, 11, 12, 8, 0))
    routines.mark_step(run["id"], 0, "done", base=base)
    rendered = routines.render_run(routines.load_run(run["id"], base=base))
    assert "1 of 6 steps done" in rendered
    assert "[x] 1. Read the morning briefing" in rendered


def test_missing_and_corrupt_packs_are_plain_nothings(tmp_path):
    base = _base(tmp_path)
    assert routines.load_pack("no-such-pack", base=base) is None
    assert routines.list_packs(base=base) == []
    ok, msg = routines.start_pack("no-such-pack", base=base)
    assert not ok
    assert "no routine pack" in msg
    d = base / "self" / "routine_packs"
    d.mkdir(parents=True)
    (d / "broken.json").write_text("{not json", encoding="utf-8")
    assert routines.list_packs(base=base) == []
    assert routines.load_pack("broken", base=base) is None


def test_owner_edited_pack_is_what_starts_next(tmp_path):
    base = _base(tmp_path)
    routines.ensure_default_packs(base=base)
    path = (base / "self" / "routine_packs" / "weekly-shop.json")
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["steps"].append({"text": "Buy oat milk"})
    path.write_text(json.dumps(edited), encoding="utf-8")
    ok, run = routines.start_pack(
        "weekly-shop", base=base, now=datetime(2026, 11, 12, 9, 0))
    assert ok
    assert run["steps"][-1]["text"] == "Buy oat milk"
    assert len(run["steps"]) == 6
