"""Tests for manual backup / restore (the file she moves herself).

Nothing here touches the real self/ or the real backups/:
every test builds scratch trees under tmp_path and passes
base= explicitly. What these tests prove is the shape — the
export set (self/ + projects/ text + tasks.md, secrets and
sync bookkeeping left out), the manifest rule (a hash that
fails refuses the whole restore and names the file), the
round-trip (export → fresh tree → restore → identical),
the pre-restore copy, the corrupt-file refusal, and the
CLI + GUI buttons that match.

Live proof (a real file moved between her T430 and her
phone, then restored) needs her two real machines and has
not happened — the phone half comes at port time.
"""

import hashlib
import json
import sys
import tkinter as tk
from argparse import Namespace
from pathlib import Path
from tkinter import ttk

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import backup as backupmod
import main as mainmod


def _tree(tmp_path, name, files):
    """A scratch Wren tree: {relative path: text or bytes}."""
    root = tmp_path / name
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root


def _read(root, rel):
    return (root / rel).read_text(encoding="utf-8")


GOOD_TREE = {
    "self/memories.json": '{"rows": [{"text": "Bunny likes tea"}]}',
    "self/people.json": '{"people": [{"name": "Violet"}]}',
    "self/switches.json": '{"master": true}',
    "self/job_trust.json": '{"filing": {"clean": 3}}',
    "self/longrun.json": '{"state": "idle"}',
    "tasks.md": "- file the papers\n",
    "projects/shelf/notes.md": "# shelf notes\n",
}

SECRET_NAMES = (
    "discord_secret.json",
    "my_token.txt",
    "id_rsa",
    "creds.pem",
    ".env",
    "my secret notes.txt",
)


# --- the export set -------------------------------------------------

def test_export_excludes_every_secret_pattern(tmp_path):
    files = dict(GOOD_TREE)
    for name in SECRET_NAMES:
        files["self/%s" % name] = "do-not-travel"
    files["projects/hidden_token.md"] = "do-not-travel either"
    root = _tree(tmp_path, "a", files)
    dest = tmp_path / "out.json"
    res = backupmod.export_backup(str(dest), base=root)
    assert res["ok"], res
    assert res["secrets_left_out"] >= len(SECRET_NAMES) + 1
    for rel in res["files"]:
        for name in SECRET_NAMES:
            assert name not in rel
    assert "projects/hidden_token.md" not in res["files"]
    assert "self/memories.json" in res["files"]


def test_export_excludes_sync_bookkeeping(tmp_path):
    files = dict(GOOD_TREE)
    files["self/sync-state.json"] = '{"baseline": {}}'
    files["self/sync/sync-config-pc.xml"] = "<xml/>"
    files["self/sync-conflicts/append.txt"] = "kept phone edit"
    root = _tree(tmp_path, "a", files)
    res = backupmod.export_backup(str(tmp_path / "out.json"), base=root)
    assert res["ok"], res
    for rel in res["files"]:
        assert "sync-state.json" not in rel
        assert not rel.startswith("self/sync")
        assert not rel.startswith("self/sync-conflicts")


def test_export_skips_non_text_project_files(tmp_path):
    files = dict(GOOD_TREE)
    files["projects/clip.wav"] = b"\x00\x01\x02\x03"
    root = _tree(tmp_path, "a", files)
    res = backupmod.export_backup(str(tmp_path / "out.json"), base=root)
    assert res["ok"], res
    assert "projects/clip.wav" not in res["files"]
    assert any(s["path"] == "projects/clip.wav"
               for s in res["skipped"])


# --- round-trip -----------------------------------------------------

def test_round_trip_is_identical(tmp_path):
    files = dict(GOOD_TREE)
    files["self/memories.db"] = b"\x00\x01\x02sqlite-bytes"
    src = _tree(tmp_path, "src", files)
    dest = tmp_path / "carry.json"
    res = backupmod.export_backup(str(dest), base=src)
    assert res["ok"], res
    dst = _tree(tmp_path, "dst", {})
    out = backupmod.restore_backup(str(dest), base=dst)
    assert out["ok"], out
    for rel, content in files.items():
        got = (dst / rel).read_bytes()
        want = (content if isinstance(content, bytes)
                else content.encode("utf-8"))
        assert got == want, rel
    assert out["pre_restore"]
    assert Path(out["pre_restore"]).is_dir()


def test_restore_reports_what_was_restored(tmp_path):
    src = _tree(tmp_path, "src", GOOD_TREE)
    dest = tmp_path / "carry.json"
    assert backupmod.export_backup(str(dest), base=src)["ok"]
    dst = _tree(tmp_path, "dst", {
        "self/memories.json": '{"rows": []}',
    })
    out = backupmod.restore_backup(str(dest), base=dst)
    assert out["ok"], out
    assert "self/memories.json" in out["restored"]
    assert "self/people.json" in out["added"]
    assert _read(dst, "self/people.json") == GOOD_TREE["self/people.json"]


# --- the manifest rule ----------------------------------------------

def test_manifest_mismatch_refuses_restore(tmp_path):
    src = _tree(tmp_path, "src", GOOD_TREE)
    dest = tmp_path / "carry.json"
    assert backupmod.export_backup(str(dest), base=src)["ok"]
    payload = json.loads(dest.read_text(encoding="utf-8"))
    payload["files"]["self/memories.json"] = '{"rows": [{"text": "forged"}]}'
    dest.write_text(json.dumps(payload), encoding="utf-8")
    dst = _tree(tmp_path, "dst", GOOD_TREE)
    before = (dst / "self/memories.json").read_bytes()
    out = backupmod.restore_backup(str(dest), base=dst)
    assert not out["ok"]
    assert "self/memories.json" in out["message"]
    assert (dst / "self/memories.json").read_bytes() == before
    assert _read(dst, "self/people.json") == GOOD_TREE["self/people.json"]


def test_corrupt_file_refuses_and_leaves_data_untouched(tmp_path):
    dst = _tree(tmp_path, "dst", GOOD_TREE)
    before = {rel: (dst / rel).read_bytes() for rel in GOOD_TREE}
    bad = tmp_path / "not-json.txt"
    bad.write_text("this is not json at all", encoding="utf-8")
    out = backupmod.restore_backup(str(bad), base=dst)
    assert not out["ok"]
    cut = tmp_path / "cut.json"
    cut.write_text('{"format": "wren-manual-backup", "vers', encoding="utf-8")
    out = backupmod.restore_backup(str(cut), base=dst)
    assert not out["ok"]
    for rel, data in before.items():
        assert (dst / rel).read_bytes() == data, rel


def test_restore_refuses_secret_in_backup(tmp_path):
    payload = {
        "format": "wren-manual-backup",
        "version": 1,
        "made": "2026-11-12T06:00:00Z",
        "files": {"self/discord_secret.json": "token-here",
                  "self/memories.json": "{}"},
        "skipped": [],
        "manifest": {},
    }
    for rel, text in payload["files"].items():
        payload["manifest"][rel] = hashlib.sha256(
            text.encode("utf-8")).hexdigest()
    dest = tmp_path / "sneaky.json"
    dest.write_text(json.dumps(payload), encoding="utf-8")
    dst = _tree(tmp_path, "dst", GOOD_TREE)
    out = backupmod.restore_backup(str(dest), base=dst)
    assert not out["ok"]
    assert "discord_secret" in out["message"]
    assert not (dst / "self/discord_secret.json").exists()
    assert _read(dst, "self/memories.json") == GOOD_TREE["self/memories.json"]


def test_restore_refuses_path_traversal(tmp_path):
    payload = {
        "format": "wren-manual-backup",
        "version": 1,
        "made": "2026-11-12T06:00:00Z",
        "files": {"../evil.txt": "out",
                  "self/memories.json": "{}"},
        "skipped": [],
        "manifest": {},
    }
    for rel, text in payload["files"].items():
        payload["manifest"][rel] = hashlib.sha256(
            text.encode("utf-8")).hexdigest()
    dest = tmp_path / "escape.json"
    dest.write_text(json.dumps(payload), encoding="utf-8")
    dst = _tree(tmp_path, "dst", GOOD_TREE)
    out = backupmod.restore_backup(str(dest), base=dst)
    assert not out["ok"]
    assert not (tmp_path / "evil.txt").exists()


def test_restore_never_deletes_files_not_in_backup(tmp_path):
    src = _tree(tmp_path, "src", GOOD_TREE)
    dest = tmp_path / "carry.json"
    assert backupmod.export_backup(str(dest), base=src)["ok"]
    dst = _tree(tmp_path, "dst", dict(GOOD_TREE))
    (dst / "self/newer.json").write_text('{"since": "export"}',
                                         encoding="utf-8")
    out = backupmod.restore_backup(str(dest), base=dst)
    assert out["ok"], out
    assert (dst / "self/newer.json").read_text(encoding="utf-8") == \
        '{"since": "export"}'


# --- pre-restore copy ------------------------------------------------

def test_pre_restore_copy_exists_after_restore(tmp_path):
    src = _tree(tmp_path, "src", GOOD_TREE)
    dest = tmp_path / "carry.json"
    assert backupmod.export_backup(str(dest), base=src)["ok"]
    old_memories = '{"rows": [{"text": "the old words"}]}'
    dst = _tree(tmp_path, "dst", {
        "self/memories.json": old_memories,
        "self/people.json": '{"people": []}',
    })
    out = backupmod.restore_backup(str(dest), base=dst)
    assert out["ok"], out
    kept = Path(out["pre_restore"]) / "self" / "memories.json"
    assert kept.is_file()
    assert kept.read_text(encoding="utf-8") == old_memories
    assert _read(dst, "self/memories.json") == GOOD_TREE["self/memories.json"]


# --- empty tree, blocked state ---------------------------------------

def test_empty_self_produces_valid_file(tmp_path):
    root = _tree(tmp_path, "empty", {})
    dest = tmp_path / "empty.json"
    res = backupmod.export_backup(str(dest), base=root)
    assert res["ok"], res
    assert res["files"] == []
    checked = backupmod.validate_backup(str(dest), base=root)
    assert checked["ok"], checked
    dst = _tree(tmp_path, "dst", {})
    out = backupmod.restore_backup(str(dest), base=dst)
    assert out["ok"], out


def test_export_and_restore_proceed(tmp_path):
    files = dict(GOOD_TREE)
    files["self/switches.json"] = '{"master": true}'
    root = _tree(tmp_path, "a", files)
    res = backupmod.export_backup(str(tmp_path / "out.json"), base=root)
    assert res["ok"], res
    dest = tmp_path / "carry.json"
    src = _tree(tmp_path, "src", files)
    assert backupmod.export_backup(str(dest), base=src)["ok"]
    out = backupmod.restore_backup(str(dest), base=root)
    assert out["ok"], out


def test_blocked_when_master_off(tmp_path):
    files = dict(GOOD_TREE)
    files["self/switches.json"] = '{"master": false}'
    root = _tree(tmp_path, "a", files)
    res = backupmod.export_backup(str(tmp_path / "out.json"), base=root)
    assert not res["ok"]
    assert "Master" in res["message"]


# --- CLI ---------------------------------------------------------------

def test_cli_export_and_restore(tmp_path, monkeypatch):
    # The CLI has no --base flag, so point the module at the
    # scratch trees instead of the real one — the CLI must
    # never touch the real self/ in a test.
    src = _tree(tmp_path, "src", GOOD_TREE)
    dest = tmp_path / "cli.json"
    monkeypatch.setattr(backupmod, "BASE", src)
    rc = mainmod.cmd_manual_backup(
        Namespace(op="export", path=str(dest)))
    assert rc == 0
    assert dest.is_file()
    dst = _tree(tmp_path, "dst", {})
    monkeypatch.setattr(backupmod, "BASE", dst)
    rc = mainmod.cmd_manual_backup(
        Namespace(op="restore", path=str(dest)))
    assert rc == 0
    for rel, content in GOOD_TREE.items():
        assert (dst / rel).read_text(encoding="utf-8") == content, rel


def test_cli_restore_needs_a_path():
    rc = mainmod.cmd_manual_backup(Namespace(op="restore", path=None))
    assert rc == 2


def test_cli_unknown_operation():
    rc = mainmod.cmd_manual_backup(Namespace(op="dance", path=None))
    assert rc == 2


# --- GUI ---------------------------------------------------------------

def _build_gui():
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI audit (%s)" % e)
    root.withdraw()
    from gui.app import WrenGui
    app = WrenGui(root)
    root.update_idletasks()
    root.deiconify()
    root.update()
    return root, app


def _walk(widget, out):
    out.append(widget)
    for child in widget.winfo_children():
        _walk(child, out)


def test_gui_has_manual_backup_buttons():
    root, _app = _build_gui()
    try:
        widgets = []
        _walk(root, widgets)
        texts = [w.cget("text") for w in widgets
                 if isinstance(w, ttk.Button)]
        assert any(t.startswith("Export backup") for t in texts), texts
        assert any(t.startswith("Restore backup") for t in texts), texts
    finally:
        root.destroy()
