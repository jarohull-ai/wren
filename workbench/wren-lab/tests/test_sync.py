"""Tests for Sync (Stage 2, S8).

Nothing here touches a real second machine: there is no
Syncthing binary on this machine, no Tailscale, no network
at all. What these tests prove is the shape — the generated
config (discovery off, relaying off, pinned Tailscale
addresses only, exactly the three folders, secret files
excluded), the config validated back, the conflict rule on
simulated divergent copies (every branch, including the
phone edit preserved as a dated append and never silently
overwritten), the status report, and the switch trace.

Live proof (her T430 plus her phone, editing the same file
on both while apart, then syncing) needs her two real
machines and has not happened.
"""

import hashlib
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import sync as syncmod
import main as mainmod

# Two fake Syncthing device IDs (52 base32 chars each).
PC_ID = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567ABCDEFGHIJKLMNOPQRST"
PHONE_ID = "QRSTUVWXYZ234567ABCDEFGHIJKLMNOPQRSTUVWXYZ234567ABCD"
PC_IP = "100.64.1.10"
PHONE_IP = "100.64.1.11"


def _gen(role="pc"):
    ok, xml, ignores, problems = syncmod.generate_config(
        PC_ID, PHONE_ID, PC_IP, PHONE_IP, role=role)
    assert ok, problems
    return xml, ignores


def _two_copies(tmp_path, pc_files, phone_files):
    """Two fake Wren trees: pc/ and phone/ under tmp_path."""
    pc = tmp_path / "pc"
    phone = tmp_path / "phone"
    for root, files in ((pc, pc_files), (phone, phone_files)):
        for rel, text in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    return pc, phone


# --- secret files -------------------------------------------------
def test_secret_files_never_sync():
    assert syncmod.is_secret_file("discord_secret.json")
    assert syncmod.is_secret_file("my_token.txt")
    assert syncmod.is_secret_file("id_rsa")
    assert syncmod.is_secret_file("creds.PEM")
    assert syncmod.is_secret_file("my credentials backup.json")
    assert syncmod.is_secret_file(".env")
    assert not syncmod.is_secret_file("tasks.md")
    assert not syncmod.is_secret_file("notes.txt")
    assert not syncmod.is_secret_file("memories.json")


def test_stignore_excludes_secrets_everywhere():
    for folder_id in syncmod.SYNC_FOLDERS:
        text = syncmod.stignore_for(folder_id)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for pat in syncmod.SECRET_PATTERNS:
            assert pat in lines, (folder_id, pat)


def test_stignore_tasks_narrows_to_one_file():
    lines = [ln.strip() for ln in
             syncmod.stignore_for(syncmod.FOLDER_TASKS).splitlines()
             if ln.strip()]
    assert "!tasks.md" in lines
    assert "*" in lines


def test_validate_ignores_catches_a_missing_secret_line():
    _, ignores = _gen()
    bad = dict(ignores)
    bad[syncmod.FOLDER_SELF] = "\n".join(
        ln for ln in ignores[syncmod.FOLDER_SELF].splitlines()
        if ln.strip() != "*secret*")
    ok, problems = syncmod.validate_ignores(bad)
    assert not ok
    assert any("*secret*" in p for p in problems)


# --- config generation --------------------------------------------
def test_config_is_private_by_construction():
    xml, _ = _gen()
    root = ET.fromstring(xml)
    options = root.find("options")
    for tag in ("globalAnnounceEnabled", "localAnnounceEnabled",
                "relaysEnabled", "natEnabled"):
        assert options.find(tag).text == "false", tag
    assert options.find("urAccepted").text == "0"
    addresses = [a.text for d in root.findall("device")
                 for a in d.findall("address")]
    assert addresses == ["tcp://100.64.1.10:22000",
                         "tcp://100.64.1.11:22000"]
    assert "dynamic" not in xml
    assert "relay://" not in xml


def test_config_has_exactly_the_three_folders():
    xml, _ = _gen()
    root = ET.fromstring(xml)
    ids = sorted(f.get("id") for f in root.findall("folder"))
    assert ids == sorted(syncmod.SYNC_FOLDERS)
    assert "models" not in xml


def test_config_hub_keeps_version_history_phone_does_not():
    pc_xml, _ = _gen(role="pc")
    phone_xml, _ = _gen(role="phone")
    pc_root = ET.fromstring(pc_xml)
    phone_root = ET.fromstring(phone_xml)
    for folder in pc_root.findall("folder"):
        versioning = folder.find("versioning")
        assert versioning is not None
        assert versioning.get("type") == "staggered"
    for folder in phone_root.findall("folder"):
        assert folder.find("versioning") is None


def test_config_refuses_non_tailscale_addresses():
    for bad_ip in ("203.0.113.5", "192.168.1.10", "8.8.8.8",
                   "100.128.0.1", "not-an-ip"):
        ok, _, _, problems = syncmod.generate_config(
            PC_ID, PHONE_ID, bad_ip, PHONE_IP)
        assert not ok, bad_ip
        assert any("Tailscale" in p for p in problems)


def test_config_refuses_bad_device_ids_and_role():
    ok, _, _, problems = syncmod.generate_config(
        "not-a-device-id", PHONE_ID, PC_IP, PHONE_IP)
    assert not ok
    ok, _, _, problems = syncmod.generate_config(
        PC_ID, PHONE_ID, PC_IP, PHONE_IP, role="hub")
    assert not ok
    ok, _, _, problems = syncmod.generate_config(
        PC_ID, PHONE_ID, PC_IP, PHONE_IP,
        paths={"wren-tasks": "/tmp/x", "nope": "/tmp/y"})
    assert not ok


def test_generated_config_validates_back():
    xml, ignores = _gen()
    ok, problems = syncmod.validate_config(xml)
    assert ok, problems
    ok, problems = syncmod.validate_ignores(ignores)
    assert ok, problems


def test_validate_config_catches_tampering():
    xml, _ = _gen()
    tampered = xml.replace(
        "<relaysEnabled>false</relaysEnabled>",
        "<relaysEnabled>true</relaysEnabled>")
    ok, problems = syncmod.validate_config(tampered)
    assert not ok
    assert any("relaysEnabled" in p for p in problems)
    tampered = xml.replace("tcp://100.64.1.10:22000", "dynamic")
    ok, problems = syncmod.validate_config(tampered)
    assert not ok
    assert any("dynamic" in p for p in problems)
    tampered = xml.replace(
        "<folder id=\"wren-projects\"", "<folder id=\"wren-models\"")
    ok, problems = syncmod.validate_config(tampered)
    assert not ok


def test_stage_config_writes_files(tmp_path):
    xml, ignores = _gen()
    ok, paths = syncmod.stage_config(xml, ignores, role="pc",
                                     base=tmp_path)
    assert ok
    staged = tmp_path / "self" / "sync"
    assert (staged / "sync-config-pc.xml").exists()
    for folder_id in syncmod.SYNC_FOLDERS:
        assert (staged / ("%s.stignore" % folder_id)).exists()
    # The staged config validates back.
    staged_xml = (staged / "sync-config-pc.xml").read_text(
        encoding="utf-8")
    ok, problems = syncmod.validate_config(staged_xml)
    assert ok, problems


# --- the conflict rule --------------------------------------------
def _resolve(pc, phone, base):
    return syncmod.resolve_conflict(
        "wren-tasks/tasks.md",
        pc.encode("utf-8") if pc is not None else None,
        phone.encode("utf-8") if phone is not None else None,
        base.encode("utf-8") if base is not None else None)


def test_conflict_identical():
    r = _resolve("same", "same", "same")
    assert r["outcome"] == "identical"
    assert r["canonical"] == b"same"
    assert r["append_name"] is None


def test_conflict_pc_only_change():
    r = _resolve("pc new", "old", "old")
    assert r["outcome"] == "pc-only"
    assert r["canonical"] == b"pc new"


def test_conflict_phone_only_change():
    r = _resolve("old", "phone new", "old")
    assert r["outcome"] == "phone-only"
    assert r["canonical"] == b"phone new"


def test_conflict_both_changed_pc_wins_phone_kept():
    r = _resolve("pc version", "phone version", "old")
    assert r["outcome"] == "both-changed"
    assert r["canonical"] == b"pc version"
    assert r["append_name"] is not None
    assert "phone version" in r["append_text"]
    assert "pc version" not in r["append_text"]
    assert r["append_name"].endswith("-phone.md")


def test_conflict_new_file_one_side_only():
    r = _resolve("brand new", None, None)
    assert r["outcome"] == "pc-only"
    assert r["canonical"] == b"brand new"
    r = _resolve(None, "brand new", None)
    assert r["outcome"] == "phone-only"
    assert r["canonical"] == b"brand new"


def test_conflict_both_created_differently():
    r = _resolve("pc created", "phone created", None)
    assert r["outcome"] == "both-changed"
    assert r["canonical"] == b"pc created"
    assert "phone created" in r["append_text"]


def test_conflict_secret_file_refused():
    r = syncmod.resolve_conflict(
        "wren-self/discord_secret.json",
        b"pc token", b"phone token", b"old token")
    assert r["outcome"] == "refused-secret"
    assert r["canonical"] is None
    assert r["append_name"] is None


def test_classify_sorts_every_branch():
    baseline = {"wren-tasks/tasks.md": "a",
                "wren-projects/p.md": "b",
                "wren-self/s.md": "c"}
    pc = {"wren-tasks/tasks.md": "a",
          "wren-projects/p.md": "b2",
          "wren-self/s.md": "c2",
          "wren-projects/new-pc.md": "n"}
    phone = {"wren-tasks/tasks.md": "a",
             "wren-projects/p.md": "b3",
             "wren-self/s.md": "c",
             "wren-projects/new-phone.md": "n"}
    groups = syncmod.classify(pc, phone, baseline)
    assert groups["synced"] == ["wren-tasks/tasks.md"]
    assert groups["pending_pc"] == ["wren-self/s.md"]
    assert groups["pending_phone"] == []
    assert groups["conflicted"] == ["wren-projects/p.md"]
    assert groups["new_pc"] == ["wren-projects/new-pc.md"]
    assert groups["new_phone"] == ["wren-projects/new-phone.md"]


# --- resolve across two simulated copies ---------------------------
def test_resolve_dry_run_writes_nothing(tmp_path):
    pc, phone = _two_copies(
        tmp_path,
        {"tasks.md": "pc tasks", "self/notes.md": "pc notes"},
        {"tasks.md": "phone tasks", "self/notes.md": "phone notes"})
    state_base = tmp_path / "state"
    syncmod.save_state(
        {"files": {
            "wren-tasks/tasks.md": {
                "sha256": hashlib.sha256(b"old tasks").hexdigest(),
                "updated": "2026-11-11T00:00:00"},
            "wren-self/notes.md": {
                "sha256": hashlib.sha256(b"old notes").hexdigest(),
                "updated": "2026-11-11T00:00:00"}},
         "conflicts": []},
        base=state_base)
    ok, report = syncmod.resolve_directories(
        pc, phone, base=state_base, apply=False)
    assert ok
    assert not report["applied"]
    assert sorted(r["outcome"] for r in report["resolved"]) == [
        "both-changed", "both-changed"]
    # Dry run wrote nothing anywhere: the PC files are
    # untouched, no conflicts directory appeared, and the
    # baseline still holds the old hashes.
    assert (pc / "tasks.md").read_text() == "pc tasks"
    assert not (pc / "self" / "sync-conflicts").exists()
    state = syncmod.load_state(base=state_base)
    assert state["files"]["wren-tasks/tasks.md"]["sha256"] == \
        hashlib.sha256(b"old tasks").hexdigest()
    assert state["conflicts"] == []


def test_resolve_apply_keeps_phone_edit_and_updates_baseline(
        tmp_path):
    pc, phone = _two_copies(
        tmp_path,
        {"tasks.md": "pc tasks", "self/notes.md": "pc notes"},
        {"tasks.md": "phone tasks", "self/notes.md": "phone notes"})
    state_base = tmp_path / "state"
    syncmod.save_state(
        {"files": {
            "wren-tasks/tasks.md": {
                "sha256": hashlib.sha256(b"old tasks").hexdigest(),
                "updated": "2026-11-11T00:00:00"},
            "wren-self/notes.md": {
                "sha256": hashlib.sha256(b"old notes").hexdigest(),
                "updated": "2026-11-11T00:00:00"}},
         "conflicts": []},
        base=state_base)
    ok, report = syncmod.resolve_directories(
        pc, phone, base=state_base, apply=True)
    assert ok
    assert report["applied"]
    # PC copy wins, phone edit preserved as a dated append in
    # the PC tree's self/sync-conflicts/.
    assert (pc / "tasks.md").read_text() == "pc tasks"
    assert (pc / "self" / "notes.md").read_text() == "pc notes"
    kept = list((pc / "self" / "sync-conflicts").glob("*"))
    assert len(kept) == 2
    kept_text = "\n".join(p.read_text() for p in kept)
    assert "phone tasks" in kept_text
    assert "phone notes" in kept_text
    # Baseline now matches the canonical copies, so a second
    # run finds nothing conflicted: the phone still holds its
    # old edits, which is correct — the resolver never writes
    # to the phone; Syncthing pushes the canonical copies
    # there, and then they are synced.
    ok, report2 = syncmod.resolve_directories(
        pc, phone, base=state_base, apply=False)
    assert ok
    assert report2["conflicted"] == []
    assert report2["pending_pc"] == []
    assert sorted(report2["pending_phone"]) == [
        "wren-self/notes.md", "wren-tasks/tasks.md"]
    state = syncmod.load_state(base=state_base)
    assert len(state["conflicts"]) == 2


def test_resolve_never_syncs_a_secret_file(tmp_path):
    pc, phone = _two_copies(
        tmp_path,
        {"self/discord_secret.json": "pc token"},
        {"self/discord_secret.json": "phone token"})
    state_base = tmp_path / "state"
    ok, report = syncmod.resolve_directories(
        pc, phone, base=state_base, apply=True)
    assert ok
    assert report["resolved"] == []
    assert report["refused"] == []
    # The secret file was never even inventoried: no conflict,
    # no append, no baseline row for it.
    assert not (state_base / "self" / "sync-conflicts").exists()
    state = syncmod.load_state(base=state_base)
    assert "wren-self/discord_secret.json" not in state["files"]
    assert (pc / "self" / "discord_secret.json").read_text() == \
        "pc token"


def test_snapshot_never_lists_secrets_or_bookkeeping(tmp_path):
    root = tmp_path / "tree"
    (root / "self").mkdir(parents=True)
    (root / "self" / "discord_secret.json").write_text("token")
    (root / "self" / "sync-state.json").write_text("{}")
    (root / "self" / "notes.md").write_text("hello")
    (root / "tasks.md").write_text("do things")
    snap = syncmod.snapshot_all(root)
    assert "wren-self/discord_secret.json" not in snap
    assert "wren-self/sync-state.json" not in snap
    assert "wren-self/notes.md" in snap
    assert "wren-tasks/tasks.md" in snap


# --- status ---------------------------------------------------------
def test_status_reports_switch_and_q12(tmp_path):
    summary = syncmod.status_summary(
        base=tmp_path,
        switches={"sync": False})
    assert "Sync: OFF" in summary
    assert "always-on hub" in summary
    assert "Not done" in summary  # the two-machine proof
    assert "never models" in summary


def test_status_names_excluded_secret_files(tmp_path):
    (tmp_path / "self").mkdir(parents=True)
    (tmp_path / "self" / "discord_secret.json").write_text("x")
    status = syncmod.sync_status(
        base=tmp_path, switches={"sync": True})
    assert "discord_secret.json" in " ".join(
        status["secret_files_excluded"])
    assert status["enabled"] is True
    status_off = syncmod.sync_status(
        base=tmp_path,
        switches={"sync": True, "master": False})
    assert status_off["enabled"] is False


# --- switch trace ---------------------------------------------------
def test_sync_switch_traced_everywhere():
    assert mainmod._DEFAULT_SWITCHES.get("sync") is False
    from gui import switches_info
    assert switches_info._DEFAULTS.get("sync") is False
    entries = [e for e in switches_info.SWITCHES
               if e["key"] == "sync"]
    assert len(entries) == 1
    assert entries[0]["label"]
    assert len(entries[0]["explanation"]) > 40


# --- CLI ------------------------------------------------------------
def test_cli_status_is_read_only():
    result = subprocess.run(
        [sys.executable, "main.py", "sync", "status"],
        cwd=str(BASE), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert "Sync: OFF" in result.stdout
    assert "always-on hub" in result.stdout


def test_cli_config_needs_the_four_values():
    result = subprocess.run(
        [sys.executable, "main.py", "sync", "config"],
        cwd=str(BASE), capture_output=True, text=True, timeout=120)
    assert result.returncode == 2
    assert "device ID" in result.stdout or "device ID" in result.stderr


def test_cli_check_validates_a_generated_config(tmp_path):
    xml, _ = _gen()
    path = tmp_path / "check.xml"
    path.write_text(xml, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "main.py", "sync", "check", str(path)],
        cwd=str(BASE), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert "private" in result.stdout.lower()
