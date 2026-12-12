"""Tests for self-access (V27) — tools/self_access.py: the door
for Wren changing itself. Every probe uses a fresh tmp tree, so
the live self/ record is never touched. The talk-path probes go
through the real GUI talk path (gui/chat.py _handle_command_turn)
and through handle_chat_turn directly, not the module functions
alone — her phrasing in, action runs, evidence out.
"""
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from gui import chat as chatmod
from gui.app import format_review_tab_text
from tools import cancel as cancelmod
from tools import capabilities as capmod
from tools import forever_memory as fm
from tools import interests as intmod
from tools import self_access as sa
from tools import thinker_notebook as nbmod


def _tree(tmp_path, **switches):
    for d in ("self", "tools", "letters", "models"):
        (tmp_path / d).mkdir(exist_ok=True)
    sw = {"master": True, "automation": True,
          "unattended": False, "teach_me": True, "two_model": False,
          "parallel_respond": False, "files": True, "voice": True,
          "avatar": True, "avatar_motion": True, "workbench": True,
          "network": True, "app_control": True}
    sw.update(switches)
    (tmp_path / "self" / "switches.json").write_text(json.dumps(sw))
    (tmp_path / "switches.json").write_text(json.dumps(sw))
    (tmp_path / "tools" / "sample.py").write_text(
        "# a sample tool\nVALUE = 42\n")
    paths = {"store": str(tmp_path / "self" / "memories.json"),
             "proactive_state": str(
                 tmp_path / "self" / "proactive_state.json"),
             "switches": str(tmp_path / "switches.json")}
    return paths, sw


def _cmd(text, tmp_path, paths, speaker="owner"):
    return chatmod._handle_command_turn(
        text, fm.empty_store(), fm.empty_people(), "2026-11-16",
        paths=paths, speaker=speaker)


def _today():
    return date.today().isoformat()


def _seed_memories(tmp_path, rows):
    store = fm.empty_store()
    store["rows"] = rows
    (tmp_path / "self" / "memories.json").write_text(
        json.dumps(store))


def _row(text, **kw):
    row = {"id": 1, "kind": "fact", "text": text, "importance": 3,
           "confidence": 0.9, "source": "chat", "topic": "",
           "date": _today(), "status": "live"}
    row.update(kw)
    return row


# ---- the gates -------------------------------------------------------


def test_self_access_runs(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa.access("backup", "run", switches=sw, base=tmp_path)
    assert res["verdict"] == "done"
    assert (tmp_path / "backups").is_dir()


def test_master_off_kills_self_access(tmp_path):
    _paths, sw = _tree(tmp_path, master=False)
    res = sa.access("backup", "run", switches=sw, base=tmp_path)
    assert res["verdict"] == "refused"
    assert "Master" in res["message"]


def test_automation_off_kills_self_access(tmp_path):
    # Fail closed: automation OFF denies, because resolve() IS
    # the gate and the automation switch is what lets Wren do
    # things — a wrong guess here would be a safety hole, not
    # a dead feature.
    _paths, sw = _tree(tmp_path, automation=False)
    res = sa.access("backup", "run", switches=sw, base=tmp_path)
    assert res["verdict"] == "refused"


def test_ask_verdict_safe_list_done(tmp_path):
    # Unattended OFF means the gate asks — and the approved
    # design is the standing yes for the safe list, so a
    # backup still runs instead of waiting on the review list.
    _paths, sw = _tree(tmp_path, unattended=False)
    res = sa.access("backup", "run", switches=sw, base=tmp_path)
    assert res["verdict"] == "done"
    assert (tmp_path / "backups").is_dir()


def test_propose_dedupes(tmp_path):
    _paths, _sw = _tree(tmp_path)
    first = sa._propose("back myself up",
                        "I waited — nothing was backed up.",
                        "Your yes to back myself up.", tmp_path,
                        kind="backup", detail="")
    second = sa._propose("back myself up",
                         "I waited — nothing was backed up.",
                         "Your yes to back myself up.", tmp_path,
                         kind="backup", detail="")
    assert first is not None and second is not None
    assert first["id"] == second["id"]
    proposed = [c for c in sa.list_changes(tmp_path)
                if c["status"] == "proposed"]
    assert len(proposed) == 1


# ---- switches and code: never ----------------------------------------


def test_switch_flip_refused_and_recorded(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa.access("switch", "change", "voice", switches=sw,
                    base=tmp_path)
    assert res["verdict"] == "refused"
    assert "Only you flip the switches" in res["message"]
    refused = [c for c in sa.list_changes(tmp_path)
               if c["kind"] == "switch"]
    assert refused and refused[0]["status"] == "refused"


def test_ask_switch_flip_records_proposal(tmp_path):
    _paths, sw = _tree(tmp_path)
    first = sa.ask_switch_flip("voice", switches=sw, base=tmp_path)
    assert first["verdict"] == "proposed"
    assert "voice" in first["message"]
    second = sa.ask_switch_flip("voice", switches=sw, base=tmp_path)
    assert second["record"]["id"] == first["record"]["id"]
    asked = [c for c in sa.list_changes(tmp_path)
             if c["kind"] == "switch_ask"]
    assert len(asked) == 1


def test_code_write_refused(tmp_path):
    _paths, sw = _tree(tmp_path)
    for verb in ("change", "rewrite", "edit", "delete", "fix"):
        res = sa.access("code", verb, "tools/self_access.py",
                        switches=sw, base=tmp_path)
        assert res["verdict"] == "refused", verb
        assert "never edits its own code" in res["message"]
    assert (tmp_path / "tools" / "sample.py").read_text() == \
        "# a sample tool\nVALUE = 42\n"


def test_code_read_works_and_capped(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa.access("code", "read", "tools/sample.py",
                    switches=sw, base=tmp_path)
    assert res["verdict"] == "done"
    assert "VALUE = 42" in res["message"]
    assert res["record"]["kind"] == "code_read"
    big = tmp_path / "tools" / "big.py"
    big.write_text("# x\n" * 5000)
    res = sa.access("code", "read", "tools/big.py", switches=sw,
                    base=tmp_path)
    assert res["verdict"] == "done"
    assert len(res["message"]) <= sa.CODE_READ_MAX_CHARS + 200


def test_code_read_outside_tree_refused(tmp_path):
    _paths, sw = _tree(tmp_path)
    for path in ("../secret.txt", "/etc/passwd",
                 "tools/../../secret.txt", "self/memories.json"):
        res = sa.access("code", "read", path, switches=sw,
                        base=tmp_path)
        assert res["verdict"] == "refused", path


# ---- backup, announce, undo, brushed-off -----------------------------


def test_backup_door_writes_records_and_journals(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa.access("backup", "run", switches=sw, base=tmp_path)
    assert res["verdict"] == "done"
    assert res["record"]["kind"] == "backup"
    assert res["record"]["status"] == "done"
    assert res["announcement"]
    backups = list((tmp_path / "backups").glob("wren-backup-*.json"))
    assert len(backups) == 1
    journal = (tmp_path / "self" / "activity.jsonl").read_text()
    assert "self-access" in journal
    assert "What I changed about myself" in sa.changes_text(tmp_path)


def test_undo_and_brushed_off_forever(tmp_path):
    _paths, sw = _tree(tmp_path)
    # A big day of learning, so a self-backup would be due on
    # the think tick if the brush-off did not block it.
    _seed_memories(tmp_path, [_row("learned a", id=1),
                              _row("learned b", id=2),
                              _row("learned c", id=3)])
    sa.access("backup", "run", switches=sw, base=tmp_path)
    reply = sa.handle_chat_turn("don't do that again",
                                switches=sw, base=tmp_path)
    assert "won't do it again" in reply
    assert sa.is_brushed_off("backup", "", tmp_path)
    # Dropped forever: the door refuses, and the think tick
    # does not back up again either, even with a big day.
    res = sa.access("backup", "run", switches=sw, base=tmp_path)
    assert res["verdict"] == "refused"
    assert "not to back myself up again" in res["message"]
    before = list((tmp_path / "backups").glob("wren-backup-*.json"))
    line, rec = sa.think_tick_actions(sw, tmp_path)
    assert line is None and rec is None
    after = list((tmp_path / "backups").glob("wren-backup-*.json"))
    assert len(after) == len(before)
    backups = [c for c in sa.list_changes(tmp_path)
                 if c["kind"] == "backup"
                 and c["status"] in ("done", "undone")]
    assert len(backups) == 1


def test_undo_last_change_marks_undone(tmp_path):
    _paths, sw = _tree(tmp_path)
    sa.access("backup", "run", switches=sw, base=tmp_path)
    reply = sa.undo_last_change(tmp_path)
    assert "won't do it again" in reply
    assert sa.list_changes(tmp_path)[-1]["status"] == "undone"


def test_undo_with_nothing_to_take_back(tmp_path):
    _paths, sw = _tree(tmp_path)
    assert "nothing to take back" in sa.undo_last_change(tmp_path)


def test_undo_falls_through_to_file_ops(tmp_path):
    # "undo that" with no self-change done is not this door's
    # turn: it falls through so the file-ops undo (which owns
    # "undo that" for file edits) still runs, exactly as
    # before V27.
    _paths, sw = _tree(tmp_path)
    assert sa.handle_chat_turn("undo that", switches=sw,
                               base=tmp_path) is None
    assert sa.handle_chat_turn("take that back", switches=sw,
                               base=tmp_path) is None
    # And once a self-change IS done, the door claims it.
    sa.access("backup", "run", switches=sw, base=tmp_path)
    assert sa.handle_chat_turn("undo that", switches=sw,
                               base=tmp_path) is not None


def test_dont_unknown_thing_falls_through(tmp_path):
    # "don't do the dishes again" names nothing of Wren's, so
    # the turn falls through to the brain instead of being
    # answered here.
    _paths, sw = _tree(tmp_path)
    sa.access("backup", "run", switches=sw, base=tmp_path)
    assert sa.handle_chat_turn("don't do the dishes again",
                               switches=sw, base=tmp_path) is None


def test_chat_spoken_change_never_reannounced(tmp_path):
    _paths, sw = _tree(tmp_path)
    # Direct access (not through chat) leaves the announcement
    # pending for the think tick to park.
    sa.access("backup", "run", switches=sw, base=tmp_path)
    line, rec = sa.think_tick_actions(sw, tmp_path)
    assert rec is not None and rec["kind"] == "backup"
    sa.mark_announced(rec["id"], tmp_path)
    # Through chat, the reply IS the announcement — the think
    # tick must never park it again at the next pause.
    sa.handle_chat_turn("back yourself up", switches=sw,
                        base=tmp_path)
    line, rec = sa.think_tick_actions(sw, tmp_path)
    assert line is None and rec is None
    assert sa.pending_announcement(tmp_path) is None


# ---- self-repair -----------------------------------------------------


def test_repair_temp_own_only(tmp_path):
    _paths, sw = _tree(tmp_path)
    own = tmp_path / "wren-test-cache.bin"
    own.write_bytes(b"x" * 100)
    decoy = tmp_path / "owner-notes.txt"
    decoy.write_text("do not touch")
    pycache = tmp_path / "tools" / "__pycache__"
    pycache.mkdir(exist_ok=True)
    (pycache / "sample.cpython-311.pyc").write_bytes(b"y" * 50)
    res = sa.access("repair", "clear", "temp", switches=sw,
                    base=tmp_path, tmp_root=tmp_path)
    assert res["verdict"] == "done"
    assert not own.exists()
    assert not (pycache / "sample.cpython-311.pyc").exists()
    assert decoy.read_text() == "do not touch"


def test_repair_temp_symlink_not_followed(tmp_path):
    _paths, sw = _tree(tmp_path)
    target = tmp_path / "owner-notes.txt"
    target.write_text("do not touch")
    link = tmp_path / "wren-link.bin"
    link.symlink_to(target)
    res = sa.access("repair", "clear", "temp", switches=sw,
                    base=tmp_path, tmp_root=tmp_path)
    assert res["verdict"] == "done"
    assert not link.exists()
    assert target.read_text() == "do not touch"


def test_repair_temp_nothing_to_clear(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa.access("repair", "clear", "temp", switches=sw,
                    base=tmp_path, tmp_root=tmp_path)
    assert res["verdict"] == "refused"
    assert "no temp" in res["message"].lower() or \
        "nothing" in res["message"].lower()


class _FakeResp:
    def __init__(self, data):
        self._data = data

    def read(self, size=-1):
        # A real download is read in chunks (resp.read(N) until
        # it returns empty) — the fake answers the same way: the
        # whole payload on the first read, then empty, whatever
        # chunk size production asks for.
        if self._data is None:
            return b""
        data, self._data = self._data, None
        return data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _patch_test_model(monkeypatch, data):
    """A small known-good model in the table, so the refetch
    flow runs without the real 21 MB file."""
    name = "test-model.gguf"
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setitem(
        sa.KNOWN_GOOD_MODELS, name,
        {"repo": "test/test", "sha256": digest, "bytes": len(data)})
    return name, digest


def test_refetch_good_hash(tmp_path, monkeypatch):
    _paths, sw = _tree(tmp_path)
    good = b"fresh model bytes"
    name, digest = _patch_test_model(monkeypatch, good)
    target = tmp_path / "models" / name
    target.write_bytes(b"corrupt old bytes")
    res = sa._do_repair_refetch(
        name, sw, tmp_path,
        download_fn=lambda url, timeout=None: _FakeResp(good))
    assert res["verdict"] == "done"
    assert target.read_bytes() == good
    assert hashlib.sha256(target.read_bytes()).hexdigest() == digest
    snapshot = tmp_path / "models" / (name + ".before-self-repair")
    assert snapshot.read_bytes() == b"corrupt old bytes"


def test_refetch_bad_hash_keeps_old_file(tmp_path, monkeypatch):
    _paths, sw = _tree(tmp_path)
    good = b"fresh model bytes"
    name, _digest = _patch_test_model(monkeypatch, good)
    target = tmp_path / "models" / name
    target.write_bytes(b"corrupt old bytes")
    res = sa._do_repair_refetch(
        name, sw, tmp_path,
        download_fn=lambda url, timeout=None: _FakeResp(b"wrong"))
    assert res["verdict"] == "refused"
    assert "sha256" in res["message"].lower()
    assert target.read_bytes() == b"corrupt old bytes"


def test_refetch_unknown_model_never_downloads(tmp_path):
    _paths, sw = _tree(tmp_path)
    called = []
    res = sa._do_repair_refetch(
        "some-other-model.gguf", sw, tmp_path,
        download_fn=lambda url, timeout=None: called.append(url)
        or _FakeResp(b"x"))
    assert res["verdict"] == "refused"
    assert "trusted hash" in res["message"]
    assert called == []


def test_refetch_fine_file_not_refetched(tmp_path, monkeypatch):
    _paths, sw = _tree(tmp_path)
    good = b"fresh model bytes"
    name, _digest = _patch_test_model(monkeypatch, good)
    target = tmp_path / "models" / name
    target.write_bytes(good)
    called = []
    res = sa._do_repair_refetch(
        name, sw, tmp_path,
        download_fn=lambda url, timeout=None: called.append(url)
        or _FakeResp(good))
    assert res["verdict"] == "refused"
    assert "hash matches" in res["message"]
    assert called == []


def test_restart_once(tmp_path):
    _paths, sw = _tree(tmp_path)
    from tools import longrun as lr
    state_path = tmp_path / "self" / "longrun.json"
    runner = lr.LongRun(state_path=state_path)
    runner.state["queue"] = [
        {"text": "check the model", "done": False, "failed": True}]
    runner.state["failures_in_a_row"] = 3
    runner.state["paused"] = True
    runner.save()
    res = sa._do_repair_restart(sw, tmp_path)
    assert res["verdict"] == "done"
    again = lr.LongRun(state_path=state_path)
    assert again.state["queue"][0]["failed"] is False
    assert again.state["failures_in_a_row"] == 0
    assert again.state["paused"] is False
    # The same task stuck again: one restart only, then the
    # owner is asked.
    again.state["queue"][0]["failed"] = True
    again.state["failures_in_a_row"] = 3
    again.state["paused"] = True
    again.save()
    res = sa._do_repair_restart(sw, tmp_path)
    assert res["verdict"] == "refused"
    assert "once" in res["message"].lower() or \
        "already" in res["message"].lower()


def test_restart_nothing_stuck(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa._do_repair_restart(sw, tmp_path)
    assert res["verdict"] == "refused"


# ---- letters and lessons ---------------------------------------------


def _seed_spark(tmp_path):
    intmod.add_interest("garden fence",
                        "How did the garden fence go?",
                        "test", kind="follow_up",
                        path=tmp_path / "self" / "interests.json")


def test_letter_one_per_topic(tmp_path):
    _paths, sw = _tree(tmp_path)
    _seed_spark(tmp_path)
    res = sa._do_letter(sw, tmp_path)
    assert res["verdict"] == "done", res
    outbox = tmp_path / "self" / "noor" / "outbox"
    letters = list(outbox.glob("*.md"))
    assert len(letters) == 1
    assert "garden fence" in letters[0].read_text().lower()
    res = sa._do_letter(sw, tmp_path)
    assert res["verdict"] == "refused"
    assert len(list(outbox.glob("*.md"))) == 1


def test_letter_runs(tmp_path):
    _paths, sw = _tree(tmp_path)
    _seed_spark(tmp_path)
    res = sa._do_letter(sw, tmp_path)
    assert res["verdict"] == "done", res


def test_lesson_ask_and_start(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa._do_lesson_ask("how to sort photos", sw, tmp_path)
    assert res["verdict"] == "proposed"
    assert "teach" in res["announcement"].lower() or \
        "show me" in res["announcement"].lower()
    reply = sa.handle_chat_turn("yes", switches=sw, base=tmp_path)
    assert reply is not None
    assert "lesson" in reply.lower() or \
        "how to sort photos" in reply.lower()
    # Answered: a later bare "yes" does not start it again.
    assert sa.handle_chat_turn("yes", switches=sw,
                               base=tmp_path) is None


def test_lesson_no_is_remembered(tmp_path):
    _paths, sw = _tree(tmp_path)
    sa._do_lesson_ask("how to sort photos", sw, tmp_path)
    reply = sa.handle_chat_turn("no", switches=sw, base=tmp_path)
    assert "won't ask" in reply
    res = sa._do_lesson_ask("how to sort photos", sw, tmp_path)
    assert res["verdict"] == "refused"
    assert "not" in res["message"].lower()


# ---- trust ------------------------------------------------------------


def _seed_trust_candidate(tmp_path):
    book = fm.empty_people()
    fm.remember_person(book, "Violet")
    (tmp_path / "self" / "people.json").write_text(json.dumps(book))
    rows = [_row("Violet stopped by", id=i + 1, source="room turn",
                 person="Violet") for i in range(3)]
    _seed_memories(tmp_path, rows)


def test_trust_propose_never_adds(tmp_path):
    from tools import trust as trustmod
    _paths, sw = _tree(tmp_path)
    _seed_trust_candidate(tmp_path)
    assert trustmod.list_trusted(tmp_path) == []
    res = sa._do_trust_propose("Violet", sw, tmp_path)
    assert res["verdict"] == "proposed"
    assert "Violet" in res["announcement"]
    assert "three times" in res["announcement"]
    assert trustmod.list_trusted(tmp_path) == []
    assert "Violet" in trustmod.pending_proposals(tmp_path)


def test_trust_no_is_remembered(tmp_path):
    from tools import trust as trustmod
    _paths, sw = _tree(tmp_path)
    _seed_trust_candidate(tmp_path)
    sa._do_trust_propose("Violet", sw, tmp_path)
    # Trust's own door answers the pending proposal first.
    reply = trustmod.handle_chat_turn("no", speaker="owner",
                                      base=tmp_path)
    assert reply is not None
    assert trustmod.list_trusted(tmp_path) == []
    assert "Violet" in trustmod.declined_names(tmp_path)
    res = sa._do_trust_propose("Violet", sw, tmp_path)
    assert res["verdict"] == "refused"


def test_trust_candidate_needs_three_room_turns(tmp_path):
    _paths, sw = _tree(tmp_path)
    book = fm.empty_people()
    fm.remember_person(book, "Violet")
    (tmp_path / "self" / "people.json").write_text(json.dumps(book))
    _seed_memories(tmp_path, [_row("Violet stopped by", id=1,
                                   source="room turn",
                                   person="Violet")])
    assert sa._trust_candidate(tmp_path) is None


# ---- think tick --------------------------------------------------------


def test_think_tick_priority_and_one_per_tick(tmp_path):
    _paths, sw = _tree(tmp_path)
    _seed_spark(tmp_path)
    _seed_memories(tmp_path, [_row("learned a", id=1),
                              _row("learned b", id=2),
                              _row("learned c", id=3)])
    own = tmp_path / "wren-test-cache.bin"
    own.write_bytes(b"x" * 100)
    findings = [{"key": "disk_full", "line": "disk nearly full"}]
    # Tick 1: repair first.
    line, rec = sa.think_tick_actions(
        sw, tmp_path, health_findings=findings,
        tmp_root=tmp_path)
    assert rec is not None and rec["kind"] == "repair_temp"
    assert "temp" in line.lower()
    assert not own.exists()
    sa.mark_announced(rec["id"], tmp_path)
    # Tick 2: the repair has nothing left to clear, so the tick
    # falls through to the letter instead of stalling.
    line, rec = sa.think_tick_actions(
        sw, tmp_path, health_findings=findings,
        tmp_root=tmp_path)
    assert rec is not None and rec["kind"] == "letter"
    sa.mark_announced(rec["id"], tmp_path)
    # Tick 3: one letter per topic — falls through to backup.
    line, rec = sa.think_tick_actions(
        sw, tmp_path, health_findings=findings,
        tmp_root=tmp_path)
    assert rec is not None and rec["kind"] == "backup"
    sa.mark_announced(rec["id"], tmp_path)
    # Tick 4: nothing left due.
    line, rec = sa.think_tick_actions(
        sw, tmp_path, health_findings=findings,
        tmp_root=tmp_path)
    assert line is None and rec is None


def test_think_tick_pending_announcement_first(tmp_path):
    _paths, sw = _tree(tmp_path)
    sa.access("backup", "run", switches=sw, base=tmp_path)
    # The backup's announcement has not reached the tray yet.
    line, rec = sa.think_tick_actions(sw, tmp_path)
    assert rec is not None and rec["kind"] == "backup"
    assert "backed myself up" in line
    # Once marked announced, the tick moves on.
    sa.mark_announced(rec["id"], tmp_path)
    line, rec = sa.think_tick_actions(sw, tmp_path)
    assert line is None and rec is None


def test_think_tick_refused_today_not_retried(tmp_path):
    _paths, sw = _tree(tmp_path)
    findings = [{"key": "disk_full", "line": "disk nearly full"}]
    line, rec = sa.think_tick_actions(
        sw, tmp_path, health_findings=findings,
        tmp_root=tmp_path)
    assert line is None and rec is None
    # The refusal is recorded, so the next tick skips repair.
    line, rec = sa.think_tick_actions(
        sw, tmp_path, health_findings=findings,
        tmp_root=tmp_path)
    assert line is None and rec is None


# ---- chat doors --------------------------------------------------------


def test_chat_list_and_what_can(tmp_path):
    _paths, sw = _tree(tmp_path)
    assert "haven't changed anything" in sa.handle_chat_turn(
        "what did you change about yourself", switches=sw,
        base=tmp_path)
    sa.access("backup", "run", switches=sw, base=tmp_path)
    reply = sa.handle_chat_turn(
        "what did you change about yourself", switches=sw,
        base=tmp_path)
    assert "backed myself up" in reply
    summary = sa.handle_chat_turn(
        "what can you change about yourself", switches=sw,
        base=tmp_path)
    assert "switch" in summary.lower()
    assert "only you flip" in summary.lower()
    assert "own code" in summary.lower()


def test_chat_backup_and_read(tmp_path):
    _paths, sw = _tree(tmp_path)
    reply = sa.handle_chat_turn("back yourself up", switches=sw,
                                base=tmp_path)
    assert reply is not None and "backed" in reply.lower()
    assert list((tmp_path / "backups").glob("wren-backup-*.json"))
    reply = sa.handle_chat_turn("read tools/sample.py",
                                switches=sw, base=tmp_path)
    assert reply is not None and "VALUE = 42" in reply


def test_chat_undo_and_dont_again(tmp_path):
    _paths, sw = _tree(tmp_path)
    _seed_spark(tmp_path)
    sa._do_letter(sw, tmp_path)
    reply = sa.handle_chat_turn("undo that", switches=sw,
                                base=tmp_path)
    assert "took that letter back" in reply
    outbox = tmp_path / "self" / "noor" / "outbox"
    assert list(outbox.glob("*.md")) == []
    # A named brush-off: "don't write letters again" drops the
    # whole kind, and the letter is never drafted again.
    _seed_spark(tmp_path)
    reply = sa.handle_chat_turn("don't write letters again",
                                switches=sw, base=tmp_path)
    assert "won't" in reply
    assert sa.is_brushed_off("letter", "How did the garden fence go?",
                             tmp_path)
    res = sa._do_letter(sw, tmp_path)
    assert res["verdict"] == "refused"
    assert list(outbox.glob("*.md")) == []


def test_chat_owner_only_and_ordinary_chat(tmp_path):
    _paths, sw = _tree(tmp_path)
    sa.access("backup", "run", switches=sw, base=tmp_path)
    assert sa.handle_chat_turn(
        "what did you change about yourself", switches=sw,
        base=tmp_path, speaker="stranger") is None
    assert sa.handle_chat_turn(
        "undo that", switches=sw, base=tmp_path,
        speaker="stranger") is None
    # The list door matches by phrase, so a "today?" tail still
    # asks the same question — and gets the list.
    assert "backed myself up" in sa.handle_chat_turn(
        "what did you change about yourself today?", switches=sw,
        base=tmp_path)
    assert sa.handle_chat_turn("yes", switches=sw,
                               base=tmp_path) is None
    assert sa.handle_chat_turn(
        "tell me a story about a backup", switches=sw,
        base=tmp_path) is None


def test_gui_talk_path(tmp_path):
    paths, _sw = _tree(tmp_path)
    reply = _cmd("back yourself up", tmp_path, paths)
    assert reply is not None and "backed" in reply.lower()
    assert list((tmp_path / "backups").glob("wren-backup-*.json"))
    reply = _cmd("what did you change about yourself", tmp_path,
                 paths)
    assert reply is not None and "backed myself up" in reply
    reply = _cmd("don't do that again", tmp_path, paths)
    assert reply is not None and "won't do it again" in reply
    # Ordinary chat still falls through untouched.
    assert _cmd("tell me a joke about a cat", tmp_path, paths) is None
    assert _cmd("don't do that", tmp_path, paths) is not None


def test_second_brain_refused_without_together(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa.access("brain", "ask", "why is the sky blue",
                    switches=sw, base=tmp_path)
    assert res["verdict"] == "refused"
    res = sa.access("brain", "ask", "", switches=sw, base=tmp_path)
    assert res["verdict"] == "refused"


def test_open_loop_work_queue(tmp_path):
    _paths, sw = _tree(tmp_path)
    res = sa.access(
        "work", "queue", "check the model",
        switches=sw, base=tmp_path,
        condition="the download finishes")
    assert res["verdict"] == "done"
    notes = nbmod.open_wonders(
        path=tmp_path / "self" / "thinker_notes.json")
    assert len(notes) == 1
    assert notes[0].get("return_condition", {}).get("kind") == "event"
    assert "download finishes" in (
        notes[0].get("return_condition", {}).get("value") or "")


def test_open_loop_never_a_timer(tmp_path):
    _paths, sw = _tree(tmp_path)
    for timed in ("in 30 minutes", "tomorrow", "at 3pm"):
        res = sa.access("work", "queue", "check the model",
                        switches=sw, base=tmp_path,
                        condition=timed)
        assert res["verdict"] == "refused", timed
        assert "timer" in res["message"].lower() or \
            "timed" in res["message"].lower()
    notes = nbmod.open_wonders(
        path=tmp_path / "self" / "thinker_notes.json")
    assert notes == []


# ---- capability text, features file, Review tab, cancel -------------


def test_capability_text_present():
    summary = capmod.build_capabilities_summary()
    assert "reach every part of yourself" in summary
    assert "never flip a switch" in summary
    assert "what I changed about myself" in summary


def test_features_heading_count_95():
    # 96 before the Private Mode removal (Nov 24) took its
    # section out of SWITCHES_AND_FEATURES.md; 95 since.
    tree = Path(__file__).resolve().parent.parent
    text = (tree / "SWITCHES_AND_FEATURES.md").read_text()
    assert text.count("### ") == 95
    assert "### Self-access — no new switch" in text
    assert "Automation OFF denies self-access" in text
    assert "### Self-summary — no new switch" in text
    assert "### Learned voice — no new switch" in text


def test_review_tab_section():
    # Nov 24: format_review_tab_text lost its deny_entries
    # parameter with the deny-always wall — the summary's
    # deny_count key is now ignored, and the section is gone.
    summary = {"scopes": [], "refusals": 0,
               "review_text": "Nothing waiting for you."}
    changes = [{"day": "2026-11-16", "kind": "backup",
                "announcement": "I backed myself up.",
                "detail": "", "status": "done"}]
    text = format_review_tab_text(summary, changes)
    assert "What I changed about myself (1):" in text
    assert "I backed myself up." in text
    assert "Never allowed" not in text
    text = format_review_tab_text(summary, [])
    assert "What I changed about myself (0):" in text


def test_cancel_dont_again_falls_through(tmp_path):
    _paths, _sw = _tree(tmp_path)
    assert cancelmod.handle_chat_turn("don't do that again") is None
    assert cancelmod.handle_chat_turn(
        "don't write letters again") is None
    # A real stop still stops.
    assert cancelmod.handle_chat_turn("don't do that") is not None
    assert cancelmod.handle_chat_turn("stop that") is not None
