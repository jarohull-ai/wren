"""Never overwrite switches.json from empty (audit decision 1,
Bunny, Nov 21 ~22:40 CST).

A corrupt switches file still reads fail-open — the defaults —
but no flip may destroy it: one flip can never wipe the settings
stored there. Every path that writes the file (GUI + CLI + the
per-key setters) runs the same guard first, and a refused write
says so plainly and leaves the file byte-identical.

All tests use temporary switches files only — the live self/ is
never touched. Invented examples only. Genderless language
throughout.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))

import main as mainmod
from gui import switches_info
from tools import brain as brainmod
from tools import soak as soakmod
from tools import switches as switches_mod
from tools import system_audio as sysaudio_mod
from tools import two_model as twomod
from tools import voice as voicemod


def _seed(tmp_path, text):
    path = tmp_path / "switches.json"
    path.write_text(text, encoding="utf-8")
    return path


def _seed_good(tmp_path, **states):
    return _seed(tmp_path, json.dumps(states))


def _seed_corrupt(tmp_path):
    # Truncated JSON: the realistic corruption shape — a write
    # cut off mid-file.
    return _seed(tmp_path, '{"voice": true, "network": true, "avat')


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


# --- the guard itself -------------------------------------------------

def test_guard_allows_missing_file(tmp_path):
    path = tmp_path / "switches.json"
    assert switches_mod.write_guard_reason(path, {"voice": True}) is None


def test_guard_allows_empty_file(tmp_path):
    path = _seed(tmp_path, "")
    assert switches_mod.write_guard_reason(path, {"voice": True}) is None


def test_guard_allows_blank_object(tmp_path):
    path = _seed(tmp_path, "{}")
    assert switches_mod.write_guard_reason(path, {"voice": True}) is None


def test_guard_allows_write_keeping_stored_keys(tmp_path):
    path = _seed_good(tmp_path, voice=True, network=True,
                      avatar=False)
    assert switches_mod.write_guard_reason(
        path, {"voice": False, "network": True, "avatar": False}) is None


def test_guard_refuses_corrupt_file(tmp_path):
    path = _seed_corrupt(tmp_path)
    reason = switches_mod.write_guard_reason(path, {"voice": True})
    assert reason is not None
    assert "damaged" in reason
    assert "nothing changed" in reason


def test_guard_refuses_non_object_file(tmp_path):
    path = _seed(tmp_path, "[1, 2, 3]")
    reason = switches_mod.write_guard_reason(path, {"voice": True})
    assert reason is not None
    assert "damaged" in reason


def test_guard_refuses_write_dropping_stored_keys(tmp_path):
    path = _seed_good(tmp_path, voice=True, network=True)
    reason = switches_mod.write_guard_reason(path, {"voice": False})
    assert reason is not None
    assert "lose settings" in reason
    assert "nothing changed" in reason


# --- GUI flip (switches_info.set_switch) ------------------------------

def test_flip_refused_on_corrupt_file(tmp_path):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    ok, msg = switches_info.set_switch("voice", True,
                                       switches_path=str(path))
    assert ok is False
    assert "damaged" in msg
    assert "nothing changed" in msg
    assert path.read_bytes() == before


def test_flip_saves_real_change_on_good_file(tmp_path):
    path = _seed_good(tmp_path, voice=False, network=True,
                      avatar=False, some_future_switch=True)
    ok, msg = switches_info.set_switch("voice", True,
                                       switches_path=str(path))
    assert ok
    data = _read(path)
    assert data["voice"] is True
    assert data["network"] is True
    assert data["avatar"] is False
    assert data["some_future_switch"] is True


def test_flip_saves_when_file_missing(tmp_path):
    path = tmp_path / "switches.json"
    ok, msg = switches_info.set_switch("voice", True,
                                       switches_path=str(path))
    assert ok
    assert _read(path)["voice"] is True


def test_flip_saves_when_file_empty(tmp_path):
    path = _seed(tmp_path, "")
    ok, msg = switches_info.set_switch("voice", True,
                                       switches_path=str(path))
    assert ok
    assert _read(path)["voice"] is True


def test_no_change_flip_refused_on_corrupt_file(tmp_path):
    # Flipping a switch to the value the defaults already give
    # still writes the file back — and must not clobber it.
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    ok, msg = switches_info.set_switch("voice", False,
                                       switches_path=str(path))
    assert ok is False
    assert "damaged" in msg
    assert path.read_bytes() == before


def test_alive_flip_refused_on_corrupt_file(tmp_path):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    ok, msg = switches_info.set_switch("alive_mode", True,
                                       switches_path=str(path))
    assert ok is False
    assert "damaged" in msg
    assert path.read_bytes() == before


# --- read path unchanged: corrupt still reads fail-open ----------------

def test_corrupt_file_still_reads_fail_open(tmp_path):
    path = _seed_corrupt(tmp_path)
    states = switches_info.read_switches(switches_path=str(path))
    assert states["master"] is True


# --- avatar setters -----------------------------------------------------

def test_avatar_variant_refused_on_corrupt_file(tmp_path, capsys):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    assert switches_info.set_avatar_variant(
        "signal", switches_path=str(path)) is False
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_avatar_size_refused_on_corrupt_file(tmp_path, capsys):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    assert switches_info.set_avatar_size(
        "big", switches_path=str(path)) is False
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_avatar_pair_refused_on_corrupt_file(tmp_path, capsys):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    assert switches_info.set_avatar_pair(
        True, "half", switches_path=str(path)) is False
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_avatar_pair_saves_on_good_file(tmp_path):
    path = _seed_good(tmp_path, voice=True, network=True)
    assert switches_info.set_avatar_pair(
        True, "big", switches_path=str(path)) is True
    data = _read(path)
    assert data["avatar"] is True
    assert data["avatar_size"] == "big"
    assert data["voice"] is True
    assert data["network"] is True


# --- per-key setters ------------------------------------------------------

def test_voice_setter_refused_on_corrupt_file(tmp_path, capsys):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    with pytest.raises(OSError):
        voicemod.set_voice(True, switches_path=str(path))
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_voice_setter_saves_on_good_file(tmp_path):
    path = _seed_good(tmp_path, network=True)
    assert voicemod.set_voice(True, switches_path=str(path)) is True
    data = _read(path)
    assert data["voice"] is True
    assert data["network"] is True


def test_handsfree_mode_refused_on_corrupt_file(tmp_path, capsys):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    with pytest.raises(OSError):
        voicemod.set_handsfree_mode("7s", switches_path=str(path))
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_soak_setter_refused_on_corrupt_file(tmp_path, capsys):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    with pytest.raises(OSError):
        soakmod.set_soak(True, switches_path=str(path))
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_system_audio_setter_refused_on_corrupt_file(tmp_path, capsys):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    with pytest.raises(OSError):
        sysaudio_mod.set_system_audio(True, switches_path=str(path))
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_multimodel_refused_on_corrupt_file(tmp_path):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    result = brainmod.set_multimodel(False, switches_path=str(path))
    assert result["ok"] is False
    assert "damaged" in result["error"]
    assert path.read_bytes() == before


def test_multimodel_saves_on_good_file(tmp_path):
    path = _seed_good(tmp_path, voice=True, network=True)
    result = brainmod.set_multimodel(False, switches_path=str(path))
    assert result["ok"] is True
    data = _read(path)
    assert data["multimodel"] is False
    assert data["voice"] is True
    assert data["network"] is True


def test_thinker_model_refused_on_corrupt_file(tmp_path):
    path = _seed_corrupt(tmp_path)
    before = path.read_bytes()
    result = twomod.set_thinker_model("auto", switches_path=str(path))
    assert result["ok"] is False
    assert "damaged" in result["error"]
    assert path.read_bytes() == before


def test_thinker_model_saves_on_good_file(tmp_path):
    path = _seed_good(tmp_path, voice=True)
    result = twomod.set_thinker_model("auto", switches_path=str(path))
    assert result["ok"] is True
    data = _read(path)
    assert data["thinker_model"] == ""
    assert data["voice"] is True


# --- CLI paths (main.py, BASE patched to a temp tree) --------------------

def _patch_base(monkeypatch, tmp_path):
    (tmp_path / "self").mkdir()
    monkeypatch.setattr(mainmod, "BASE", tmp_path)


def test_cli_set_switch_refused_on_corrupt_file(monkeypatch, tmp_path,
                                                capsys):
    _patch_base(monkeypatch, tmp_path)
    path = _seed_corrupt(tmp_path / "self")
    before = path.read_bytes()
    assert mainmod._set_switch("two_model", True) is None
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_cli_set_switch_saves_on_good_file(monkeypatch, tmp_path):
    _patch_base(monkeypatch, tmp_path)
    path = _seed_good(tmp_path / "self", voice=True, network=True)
    assert mainmod._set_switch("two_model", True) is True
    data = _read(path)
    assert data["two_model"] is True
    assert data["voice"] is True
    assert data["network"] is True


def test_cli_two_model_refused_on_corrupt_file(monkeypatch, tmp_path,
                                               capsys):
    _patch_base(monkeypatch, tmp_path)
    path = _seed_corrupt(tmp_path / "self")
    before = path.read_bytes()
    rc = mainmod.cmd_v15(SimpleNamespace(cmd="two-model", sub="on",
                                         text=[]))
    assert rc == 1
    out = capsys.readouterr().out
    assert "damaged" in out
    assert "Two-model is ON" not in out
    assert path.read_bytes() == before


def test_cli_two_model_saves_on_good_file(monkeypatch, tmp_path, capsys):
    _patch_base(monkeypatch, tmp_path)
    path = _seed_good(tmp_path / "self", voice=True)
    rc = mainmod.cmd_v15(SimpleNamespace(cmd="two-model", sub="on",
                                         text=[]))
    assert rc == 0
    assert "Two-model is ON" in capsys.readouterr().out
    data = _read(path)
    assert data["two_model"] is True
    assert data["voice"] is True


def test_cli_alive_on_refused_on_corrupt_file(monkeypatch, tmp_path,
                                              capsys):
    _patch_base(monkeypatch, tmp_path)
    path = _seed_corrupt(tmp_path / "self")
    before = path.read_bytes()
    rc = mainmod.cmd_v15(SimpleNamespace(cmd="alive", sub="on",
                                         text=[]))
    assert rc == 1
    out = capsys.readouterr().out
    assert "damaged" in out
    assert "Alive is ON" not in out
    assert path.read_bytes() == before


def test_cli_alive_off_refused_on_corrupt_file(monkeypatch, tmp_path,
                                               capsys):
    _patch_base(monkeypatch, tmp_path)
    path = _seed_corrupt(tmp_path / "self")
    before = path.read_bytes()
    rc = mainmod.cmd_v15(SimpleNamespace(cmd="alive", sub="off",
                                         text=[]))
    assert rc == 1
    assert "damaged" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_cli_alive_on_saves_on_good_file(monkeypatch, tmp_path, capsys):
    _patch_base(monkeypatch, tmp_path)
    path = _seed_good(tmp_path / "self", voice=False, network=True)
    rc = mainmod.cmd_v15(SimpleNamespace(cmd="alive", sub="on",
                                         text=[]))
    assert rc == 0
    assert "Alive is ON" in capsys.readouterr().out
    data = _read(path)
    assert data["alive_mode"] is True
    assert data["voice"] is True
    assert data["network"] is True
