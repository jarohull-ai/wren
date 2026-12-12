"""Stage 2 talk-path probes (Nov 15, 2026, forgiving
matching): her phrasing in, action runs, evidence out —
through the real talk path (gui/chat.py
_handle_command_turn), not the module functions alone.
Each probe asserts the ACTION's evidence (a state flip, a
stored row, a written/moved file), not just the reply
words.

Every probe uses a fresh tmp tree AND a tmp switches
file — the switch-flip door writes the switches file it
is given, and without one it would touch the live tree.
The proactive_state path mirrors production
(<tree>/self/proactive_state.json) so the taught "later"
derives the right base.
"""
import json
from pathlib import Path

from gui import chat as chatmod
from tools import dialogue_state as ds
from tools import forever_memory as fm
from tools import proactive_state as ps


def _tree(tmp_path, **switches):
    for d in ("self", "workbench", "projects", "runs"):
        (tmp_path / d).mkdir(exist_ok=True)
    docs = tmp_path / "docs"
    arch = tmp_path / "archive"
    docs.mkdir(exist_ok=True)
    arch.mkdir(exist_ok=True)
    (tmp_path / "self" / "library.json").write_text(json.dumps(
        {"folders": [str(docs), str(arch)]}))
    (docs / "report.txt").write_text("Shopping list\ntea\nmilk\n")
    (docs / "notes.md").write_text("# Old Title\nsome notes\n")
    sw = {"master": True, "files": True, "voice": False,
          "avatar": True, "avatar_motion": True,
          "workbench": True, "teach_me": False,
          "network": False, "app_control": True}
    sw.update(switches)
    sp = tmp_path / "switches.json"
    sp.write_text(json.dumps(sw))
    paths = {"store": str(tmp_path / "self" / "memories.json"),
             "proactive_state": str(
                 tmp_path / "self" / "proactive_state.json"),
             "switches": str(sp)}
    return paths, docs, arch, sp


def _cmd(text, tmp_path, paths):
    return chatmod._handle_command_turn(
        text, fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths=paths)


def _pstate(tmp_path):
    return ps.load_state(
        path=str(tmp_path / "self" / "proactive_state.json"))


# ---- the doing doors through the talk path ----------------------

def test_switch_flip_through_talk_path(tmp_path):
    paths, _docs, _arch, sp = _tree(tmp_path)
    assert _cmd("turn on voice", tmp_path, paths) == \
        "Voice is now on."
    assert json.loads(sp.read_text())["voice"] is True
    assert _cmd("is voice on?", tmp_path, paths) == "Voice is on."
    # The "turn off private mode" leg is gone with the Nov 24,
    # 2026 Private Mode removal — that switch no longer exists.


def test_file_move_undo_edit_through_talk_path(tmp_path):
    paths, docs, arch, _sp = _tree(tmp_path)
    assert _cmd("move the report.txt to the archive folder",
                tmp_path, paths) == "Moved report.txt to archive."
    assert (arch / "report.txt").exists()
    assert _cmd("undo that", tmp_path, paths).startswith(
        "Undid it")
    assert (docs / "report.txt").exists()
    assert "Changed 1 place" in _cmd(
        "in the report.txt, change tea to coffee",
        tmp_path, paths)
    assert "coffee" in (docs / "report.txt").read_text()


def test_file_delete_confirm_through_talk_path(tmp_path):
    paths, docs, _arch, _sp = _tree(tmp_path)
    assert "Delete report.txt?" in _cmd("delete the report.txt",
                                        tmp_path, paths)
    assert "Deleted report.txt" in _cmd("yes", tmp_path, paths)
    assert not (docs / "report.txt").exists()
    assert "back how it was" in _cmd("undo that", tmp_path,
                                     paths)
    assert (docs / "report.txt").exists()


def test_make_a_way_offer_and_no_through_talk_path(monkeypatch, tmp_path):
    # The make-a-way offer goes through the reasoned path:
    # with no brain to speak, the plain fallback carries the
    # offer ("I can't do that yet", "write a program"). With
    # a brain loaded the brain explains in its own words
    # instead (V37, no canned replies), so the test pins the
    # fallback by stubbing the brain to fail.
    from tools import brain as _brainmod
    monkeypatch.setattr(
        _brainmod, "generate",
        lambda *a, **kw: {"ok": False, "error": "no brain"})
    paths, _docs, _arch, _sp = _tree(tmp_path)
    reply = _cmd("sort my photos by date", tmp_path, paths)
    assert reply is not None
    assert "I can't do that yet" in reply
    assert "write a program" in reply
    assert "won't try that one" in _cmd("no", tmp_path, paths)
    # Ordinary chat never gets the offer.
    assert _cmd("how are you", tmp_path, paths) is None


def test_compound_file_ops_and_flip(tmp_path):
    paths, docs, arch, sp = _tree(tmp_path)
    reply = _cmd("move the report.txt to the archive folder "
                 "and turn on the avatar", tmp_path, paths)
    assert reply is not None
    assert "Moved report.txt to archive." in reply
    assert (arch / "report.txt").exists()
    assert json.loads(sp.read_text())["avatar"] is True


# ---- the understanding half through the talk path ---------------

def test_correction_keeps_repair_and_other_one(tmp_path):
    paths, _docs, _arch, _sp = _tree(tmp_path)
    # The desktop door claims it (no browser in the sandbox,
    # so the launch fails plainly) — the point is the
    # correction picked Firefox, recorded as the last action.
    reply = _cmd("open Chrome — no wait, Firefox", tmp_path,
                 paths)
    assert reply is not None
    assert ds.last_action(base=str(tmp_path)) == "open Firefox"
    reply = _cmd("the other one", tmp_path, paths)
    assert reply is not None
    assert ds.last_action(base=str(tmp_path)) == "open Chrome"


def test_follow_on_do_it_again(tmp_path):
    paths, _docs, _arch, _sp = _tree(tmp_path)
    first = _cmd("talk to me more", tmp_path, paths)
    assert first is not None
    assert _cmd("do it again", tmp_path, paths) == first
    assert _cmd("again", tmp_path, paths) == first
    assert _pstate(tmp_path)["talk_more"] is True


def test_bare_that_does_not_rerun(tmp_path):
    paths, _docs, _arch, _sp = _tree(tmp_path)
    assert _cmd("talk to me more", tmp_path, paths) is not None
    # A bare "that" / "it" / "do it" is an answer to a
    # question Wren asked, never a re-run of the last door
    # action — so the talk path returns None (ordinary chat).
    assert _cmd("that", tmp_path, paths) is None
    assert _cmd("do it", tmp_path, paths) is None


def test_fuzzy_ask_then_yes_and_act_at_once(tmp_path):
    paths, _docs, _arch, _sp = _tree(tmp_path)
    # Two letters garbled: asks first.
    assert _cmd("tock more", tmp_path, paths) == \
        "Did you mean 'talk more'?"
    assert _pstate(tmp_path)["talk_more"] is False
    assert _cmd("yes", tmp_path, paths) is not None
    assert _pstate(tmp_path)["talk_more"] is True
    # One letter garbled: acts at once, no question.
    assert _cmd("talk mor", tmp_path, paths) is not None
    assert _pstate(tmp_path)["talk_more"] is True


def test_garbled_switch_flip_through_talk_path(tmp_path):
    paths, _docs, _arch, sp = _tree(tmp_path)
    # One letter garbled: the fuzzy step corrects the name
    # and the flip lands.
    assert _cmd("turn on voic", tmp_path, paths) == \
        "Voice is now on."
    assert json.loads(sp.read_text())["voice"] is True
    # Two letters garbled: asks first, and the no drops it.
    assert _cmd("turn off abatir", tmp_path, paths) == \
        "Did you mean 'turn off avatar'?"
    assert json.loads(sp.read_text())["avatar"] is True
    assert "won't do that" in _cmd("no", tmp_path, paths)
    assert json.loads(sp.read_text())["avatar"] is True


def test_alias_teach_then_use_through_talk_path(tmp_path):
    paths, _docs, _arch, _sp = _tree(tmp_path)
    reply = _cmd("when I say give me some peace I mean "
                 "stay quiet", tmp_path, paths)
    assert "Got it" in reply
    # The taught phrase rewrites to the canonical command.
    reply = _cmd("give me some peace", tmp_path, paths)
    assert reply is not None
    assert _pstate(tmp_path)["quiet_until"] is not None


def test_preferences_taught_then_honoured(tmp_path):
    paths, _docs, _arch, _sp = _tree(tmp_path)
    assert "Got it" in _cmd("always use Firefox", tmp_path,
                            paths)
    from tools import preferences as pref
    assert pref.default_browser(base=str(tmp_path)) == "firefox"
    assert "firefox" in pref.preferences_block(
        base=str(tmp_path))
    assert "120 minutes" in _cmd("later means 2 hours",
                                 tmp_path, paths)
    import time
    before = time.time()
    reply = _cmd("stay quiet for later", tmp_path, paths)
    assert reply is not None
    assert "how long" not in reply.lower()
    until = _pstate(tmp_path)["quiet_until"]
    assert 115 * 60 < until - before < 125 * 60
