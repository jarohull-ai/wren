"""Tests for the Machine learning switch (Stage 2, Tasks A+B).

The switch gates only the training parts of ML (LoRA/QLoRA,
DPO, adapter training). Everyday learning stays always on.
Label: "Machine learning" (Bunny's name, Nov 15 ~01:42 CST).
The weak-machine cases run against the LIVE gate — the
sandbox has no GPU, so it IS the weak-machine probe. The
strong-machine cases inject a capable gate via monkeypatch.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gui import chat as chatmod
from gui import switches_info
from tools import forever_memory as fm
from tools import ml_tiering

STRONG_GATE = {"allowed": True, "tier": "qlora_7b",
               "methods": ["QLoRA on 1-3B models",
                           "QLoRA on 7-8B models",
                           "DPO on 1-3B models"],
               "reasons": [], "machine": "test rig",
               "vram_gb": 12.0, "ram_gb": 32.0, "has_avx2": True}


def _switches_file(tmp, data=None):
    path = os.path.join(tmp, "switches.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data or {}, fh)
    return path


def test_switch_listed_as_machine_learning():
    entries = {e["key"]: e for e in switches_info.SWITCHES}
    assert "ml_training" in entries
    entry = entries["ml_training"]
    assert entry["label"] == "Machine learning"
    # The explanation says what it does and that everyday
    # learning is not behind it; the needs live in the spec
    # line, not here, so they are not stated twice.
    assert "everyday learning" in entry["explanation"].lower()
    assert "8 GB" not in entry["explanation"]
    assert "ml_training" in switches_info._DEFAULTS
    assert switches_info._DEFAULTS["ml_training"] is False


def test_spec_line_and_note_text():
    line = ml_tiering.spec_line()
    assert "Needs a graphics card" in line
    assert "This PC:" in line
    assert "cannot run" in line  # the sandbox cannot train
    # Bunny's words, Nov 15 ~01:41 CST ("leaning" fixed to
    # "learning" — her typo rule, Nov 15 ~01:43 CST).
    assert ml_tiering.ML_TRAINING_NOTE == (
        "This AI learns without machine learning but not in "
        "the same way. Know what machine learning is before "
        "using it.")


def test_weak_machine_default_off_and_gate_wins(tmp_path):
    # No stored value: the hardware default is OFF here.
    path = _switches_file(str(tmp_path))
    assert switches_info.read_switches(path)["ml_training"] is False
    # A stored True (a switches file carried over from a
    # stronger PC) still reads as False here.
    path = _switches_file(str(tmp_path), {"ml_training": True})
    assert switches_info.read_switches(path)["ml_training"] is False


def test_weak_machine_set_switch_on_refuses_plainly(tmp_path):
    path = _switches_file(str(tmp_path))
    ok, msg = switches_info.set_switch("ml_training", True,
                                       switches_path=path)
    assert ok is False
    assert "graphics card" in msg.lower()
    assert "Machine learning stays OFF." in msg
    # Nothing was written: the file still has no True.
    data = json.loads(open(path, encoding="utf-8").read())
    assert data.get("ml_training") is not True
    assert switches_info.read_switches(path)["ml_training"] is False


def test_weak_machine_set_switch_off_works(tmp_path):
    path = _switches_file(str(tmp_path), {"ml_training": True})
    ok, msg = switches_info.set_switch("ml_training", False,
                                       switches_path=path)
    assert ok is True
    assert switches_info.read_switches(path)["ml_training"] is False


def test_chat_flip_refuses_plainly_on_weak_machine(tmp_path):
    base = tmp_path / "tree"
    (base / "self").mkdir(parents=True)
    sp = _switches_file(str(base), {"master": True})
    paths = {"switches": str(sp),
             "proactive_state": str(
                 base / "self" / "proactive_state.json")}
    reply = chatmod._handle_command_turn(
        "turn on machine learning", fm.empty_store(),
        fm.empty_people(), "2026-11-15", paths=paths)
    assert reply is not None
    assert "Machine learning stays OFF" in reply
    assert switches_info.read_switches(str(sp))["ml_training"] is False
    # The key name works in chat too.
    reply = chatmod._handle_command_turn(
        "turn on ml training", fm.empty_store(),
        fm.empty_people(), "2026-11-15", paths=paths)
    assert reply is not None
    assert "Machine learning stays OFF" in reply
    # A status ask reads the real value.
    reply = chatmod._handle_command_turn(
        "is machine learning on?", fm.empty_store(),
        fm.empty_people(), "2026-11-15", paths=paths)
    assert reply is not None and "off" in reply.lower()


def test_strong_machine_switch_turns_on(tmp_path, monkeypatch):
    # Injected capable gate: the switch is available and its
    # default is ON; flipping it on works and sticks.
    monkeypatch.setattr(ml_tiering, "training_gate",
                        lambda *a, **k: dict(STRONG_GATE))
    monkeypatch.setattr(ml_tiering, "refusal_reason",
                        lambda *a, **k: "")
    path = _switches_file(str(tmp_path))
    assert switches_info.read_switches(path)["ml_training"] is True
    ok, msg = switches_info.set_switch("ml_training", True,
                                       switches_path=path)
    assert ok is True
    assert switches_info.read_switches(path)["ml_training"] is True
    # ... and the owner can still turn it off.
    ok, _msg = switches_info.set_switch("ml_training", False,
                                        switches_path=path)
    assert ok is True
    assert switches_info.read_switches(path)["ml_training"] is False
