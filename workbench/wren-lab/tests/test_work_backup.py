"""Tests for automatic daily backups (tools/work_backup.py,
CLI `backup`, GUI Projects tab backup panel).

Everything here uses tmp dirs: no test writes into the tree's
self/, projects/ or backups/.
"""

import json
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import work_backup as backupmod


def _tree(tmp_path):
    """A small fake Wren tree: plain work, a binary capture, a
    memory file, a model file and wheels that must never be
    backed up."""
    (tmp_path / "projects" / "shelf").mkdir(parents=True)
    (tmp_path / "projects" / "shelf" / "notes.md").write_text(
        "shelf notes\n", encoding="utf-8")
    (tmp_path / "projects" / "shelf" / "tasks.md").write_text(
        "- [ ] cut the sides\n", encoding="utf-8")
    (tmp_path / "projects" / "shelf" / "deadlines.md").write_text(
        "- [ ] 2026-11-20: finish the shelf\n", encoding="utf-8")
    (tmp_path / "projects" / "shelf" / "capture.iq").write_bytes(
        b"\x00\x01\x02\x03" * 100)
    (tmp_path / "projects" / "loose.md").write_text(
        "a loose note\n", encoding="utf-8")
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "memories.json").write_text(
        '{"rows": []}\n', encoding="utf-8")
    (tmp_path / "self" / "switches.json").write_text(
        '{"master": true}\n', encoding="utf-8")
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "brain.gguf").write_bytes(b"MODEL" * 100)
    (tmp_path / "wheels").mkdir()
    (tmp_path / "wheels" / "x.whl").write_bytes(b"WHEEL" * 100)
    return tmp_path


def _when(day="2026-11-08", hour=9, minute=0):
    return datetime(2026, 11, 8, hour, minute)


# --- Collection --------------------------------------------------------

def test_collect_includes_plain_work_excludes_models_and_binary(tmp_path):
    base = _tree(tmp_path)
    included, skipped = backupmod.collect_work_files(base)
    rels = [rel for _src, rel in included]
    assert "projects/shelf/notes.md" in rels
    assert "projects/shelf/tasks.md" in rels
    assert "projects/shelf/deadlines.md" in rels
    assert "projects/loose.md" in rels
    assert "self/memories.json" in rels
    assert "self/switches.json" not in rels
    assert not any("models/" in r or "wheels/" in r for r in rels)
    assert any("capture.iq" in rel for rel, _why in skipped)
    assert all("not a plain work file" in why for _rel, why in skipped)


# --- backup_now --------------------------------------------------------

def test_backup_now_copies_plain_files_and_manifest(tmp_path):
    base = _tree(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    assert res["ok"] and res["name"] == "2026-11-08-090000"
    dest = Path(res["path"])
    assert (dest / "projects" / "shelf" / "notes.md").read_text(
        encoding="utf-8") == "shelf notes\n"
    assert (dest / "self" / "memories.json").exists()
    assert not (dest / "projects" / "shelf" / "capture.iq").exists()
    assert not (dest / "models").exists()
    manifest = json.loads((dest / "manifest.json").read_text(
        encoding="utf-8"))
    assert manifest["date"] == "2026-11-08"
    assert manifest["files"] and manifest["bytes"] > 0
    assert any(s["file"].endswith("capture.iq")
               for s in manifest["skipped"])
    assert "Backed up 5 file(s)" in res["message"]


def test_backup_now_same_second_never_overwrites(tmp_path):
    base = _tree(tmp_path)
    first = backupmod.backup_now(base, now=_when())
    second = backupmod.backup_now(base, now=_when())
    assert first["name"] != second["name"]
    assert second["name"] == "2026-11-08-090000-2"
    assert Path(first["path"]).is_dir() and Path(second["path"]).is_dir()


def test_backup_runs(tmp_path):
    base = _tree(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    assert res["ok"], res
    assert (base / "backups").exists()


# --- Rotation ----------------------------------------------------------

def test_rotation_keeps_last_seven(tmp_path):
    base = _tree(tmp_path)
    for day in range(1, 10):
        backupmod.backup_now(base, now=datetime(2026, 11, day, 9, 0))
    names = [b["name"] for b in backupmod.list_backups(base)]
    assert len(names) == 7
    assert names[0].startswith("2026-11-09")
    assert names[-1].startswith("2026-11-03")
    assert not (base / "backups" / "2026-11-01-090000").exists()
    kept, removed = backupmod.prune_backups(base, keep=7)
    assert removed == [] and len(kept) == 7


# --- daily_check ---------------------------------------------------------

def test_daily_check_runs_once_per_day(tmp_path):
    base = _tree(tmp_path)
    first = backupmod.daily_check(base, today="2026-11-08",
                                  now=_when())
    assert first["ran"] and first["ok"]
    again = backupmod.daily_check(base, today="2026-11-08",
                                  now=datetime(2026, 11, 8, 18, 0))
    assert not again["ran"] and "Already backed up today" in again["reason"]
    assert len(backupmod.list_backups(base)) == 1
    nxt = backupmod.daily_check(base, today="2026-11-09",
                                now=datetime(2026, 11, 9, 9, 0))
    assert nxt["ran"] and nxt["ok"]
    assert len(backupmod.list_backups(base)) == 2


def test_daily_check_off_switch_skips_auto_but_not_manual(tmp_path):
    base = _tree(tmp_path)
    (base / "self" / "switches.json").write_text(
        '{"master": true, "auto_backup": false}', encoding="utf-8")
    res = backupmod.daily_check(base, today="2026-11-08", now=_when())
    assert not res["ran"] and "Automatic backups are off" in res["reason"]
    assert backupmod.list_backups(base) == []
    manual = backupmod.backup_now(base, now=_when())
    assert manual["ok"]


def test_daily_check_first_run_backs_up(tmp_path):
    base = _tree(tmp_path)
    res = backupmod.daily_check(base, today="2026-11-08", now=_when())
    assert res["ran"] and res["ok"]


# --- Status ------------------------------------------------------------

def test_status_none_yet_and_after_backup(tmp_path):
    base = _tree(tmp_path)
    st = backupmod.backup_status(base, today="2026-11-08")
    assert st["last_name"] is None and st["kept"] == 0
    assert "No backup has been made yet" in st["message"]
    backupmod.backup_now(base, now=_when())
    st = backupmod.backup_status(base, today="2026-11-08")
    assert st["last_name"] == "2026-11-08-090000"
    assert st["last_files"] == 5 and st["kept"] == 1
    assert "Next backup due: tomorrow" in st["message"]
    st = backupmod.backup_status(base, today="2026-11-10")
    assert "Next backup due: today" in st["message"]
    assert "2 day(s) ago" in st["message"]


# --- Restore -------------------------------------------------------------

def test_restore_plan_says_first_then_restores_on_confirm(tmp_path):
    base = _tree(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    name = res["name"]
    # Change a work file and delete another after the backup.
    (base / "projects" / "shelf" / "notes.md").write_text(
        "CHANGED\n", encoding="utf-8")
    (base / "projects" / "loose.md").unlink()
    plan = backupmod.restore_plan(name, base)
    assert plan["ok"] and plan["found"]
    assert "projects/shelf/notes.md" in plan["would_overwrite"]
    assert "projects/loose.md" in plan["would_create"]
    # No confirm: nothing is written.
    dry = backupmod.restore(name, base, confirm=False)
    assert dry["restored"] == []
    assert (base / "projects" / "shelf" / "notes.md").read_text(
        encoding="utf-8") == "CHANGED\n"
    # Confirmed: the old words come back.
    done = backupmod.restore(name, base, confirm=True)
    assert done["ok"] and len(done["restored"]) == 5
    assert (base / "projects" / "shelf" / "notes.md").read_text(
        encoding="utf-8") == "shelf notes\n"
    assert (base / "projects" / "loose.md").exists()
    assert "Restored 5 file(s)" in done["message"]


def test_restore_unknown_name_lists_what_exists(tmp_path):
    base = _tree(tmp_path)
    backupmod.backup_now(base, now=_when())
    plan = backupmod.restore_plan("2026-01-01-000000", base)
    assert not plan["ok"] and "2026-11-08-090000" in plan["message"]
    empty = backupmod.restore_plan("2026-01-01-000000", tmp_path / "empty")
    assert not empty["ok"] and "no backups" in empty["message"].lower()


def test_restore_runs(tmp_path):
    base = _tree(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    done = backupmod.restore(res["name"], base, confirm=True)
    assert done["ok"] and done["restored"] != []


# --- The whole conversation in backups (2026-11-09) -------------------
# Bunny's order: the whole conversation goes in the backup files, so
# a restore never loses any of its memories. The log merges (never
# replaces), and a day's digest is left alone when a newer review of
# that day already exists here.

def _tree_with_history(tmp_path):
    """The fake tree plus a conversation log, a day-review digest,
    working state that must NOT travel, and a project note."""
    base = _tree(tmp_path)
    (base / "runs").mkdir()
    (base / "runs" / "chat.jsonl").write_text(
        '{"date": "2026-11-08", "speaker": "owner", "text": "hello"}\n'
        '{"date": "2026-11-08", "speaker": "helper", "text": "hello back"}\n',
        encoding="utf-8")
    (base / "runs" / "review-2026-11-08.json").write_text(
        '{"date": "2026-11-08", "notes": ["old digest"]}\n',
        encoding="utf-8")
    (base / "runs" / "last_cited.json").write_text("{}\n", encoding="utf-8")
    (base / "runs" / "workbench.log").write_text("log\n", encoding="utf-8")
    (base / "self" / "current_project.md").write_text(
        "# Chicken coop\n\n## Decisions\n- exterior plywood\n",
        encoding="utf-8")
    return base


def test_backup_now_includes_log_note_and_digests(tmp_path):
    base = _tree_with_history(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    assert res["ok"]
    dest = Path(res["path"])
    assert (dest / "runs" / "chat.jsonl").exists()
    assert (dest / "runs" / "review-2026-11-08.json").exists()
    assert (dest / "self" / "current_project.md").exists()
    # Working state stays home: regenerable, not the owner's words.
    assert not (dest / "runs" / "last_cited.json").exists()
    assert not (dest / "runs" / "workbench.log").exists()
    assert not (dest / "self" / "switches.json").exists()
    assert "Backed up 8 file(s)" in res["message"]


def test_restore_merges_chat_log_instead_of_replacing(tmp_path):
    base = _tree_with_history(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    name = res["name"]
    # Two more turns happen after the backup.
    with open(base / "runs" / "chat.jsonl", "a", encoding="utf-8") as f:
        f.write('{"date": "2026-11-09", "speaker": "owner", '
                '"text": "what does Tomas bake?"}\n')
        f.write('{"date": "2026-11-09", "speaker": "helper", '
                '"text": "blueberry bread"}\n')
    plan = backupmod.restore_plan(name, base)
    assert "runs/chat.jsonl" in plan["would_merge"]
    assert "merged, not replaced" in plan["message"]
    done = backupmod.restore(name, base, confirm=True)
    assert done["ok"] and "runs/chat.jsonl" in done["merged"]
    lines = (base / "runs" / "chat.jsonl").read_text(
        encoding="utf-8").splitlines()
    assert len(lines) == 4
    assert '"text": "hello"' in lines[0]
    assert "blueberry bread" in lines[3]


def test_restore_merging_a_prefix_changes_nothing(tmp_path):
    base = _tree_with_history(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    # No new turns since the backup: the log is already whole.
    done = backupmod.restore(res["name"], base, confirm=True)
    assert done["ok"]
    lines = (base / "runs" / "chat.jsonl").read_text(
        encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_restore_keeps_a_newer_review_digest(tmp_path):
    base = _tree_with_history(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    # A newer review of the same day lands after the backup.
    (base / "runs" / "review-2026-11-08.json").write_text(
        '{"date": "2026-11-08", "notes": ["old digest", "new digest"]}\n',
        encoding="utf-8")
    plan = backupmod.restore_plan(res["name"], base)
    assert "runs/review-2026-11-08.json" in plan["would_skip"]
    assert "runs/review-2026-11-08.json" not in plan["would_restore"]
    done = backupmod.restore(res["name"], base, confirm=True)
    assert done["ok"]
    assert "new digest" in (base / "runs" / "review-2026-11-08.json").read_text(
        encoding="utf-8")


def test_restore_creates_a_missing_review_digest(tmp_path):
    base = _tree_with_history(tmp_path)
    res = backupmod.backup_now(base, now=_when())
    (base / "runs" / "review-2026-11-08.json").unlink()
    done = backupmod.restore(res["name"], base, confirm=True)
    assert done["ok"]
    assert "runs/review-2026-11-08.json" in done["created"]
    assert "old digest" in (base / "runs" / "review-2026-11-08.json").read_text(
        encoding="utf-8")
