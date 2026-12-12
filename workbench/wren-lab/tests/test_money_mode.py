"""Stage 3 S3-8 — money mode (tools/blind_modes.py).

Bunny's behaviour, built exactly: ask when unsure; if no
one is around, do it, then report what it did and ask them
to check it — under the ≥99% confidence gate, which never
bends. No banknote engine is built in this step (decision
Q56 (c) DEFER): the mode refuses plainly rather than
guessing. Tests use a stubbed identification, never a real
banknote guess.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import blind_modes as blindmod  # noqa: E402

GATE = blindmod.MONEY_MIN_CONFIDENCE


def test_gate_is_the_99_percent_currency_budget():
    assert GATE == 0.99
    assert blindmod.reliability_budget("currency") == 0.99
    assert blindmod.reliability_budget("ocr_clean_print") == 0.99
    assert blindmod.reliability_budget("vlm_safety") == 0.0


def test_confident_owner_present_states_and_asks_to_check():
    out = blindmod.money_decision(0.995, "£20", owner_present=True)
    assert out["action"] == "state"
    assert "£20" in out["text"]
    assert "check" in out["text"].lower()


def test_confident_nobody_around_reports_and_asks_to_check():
    # Bunny's behaviour: do it, then report what it did and
    # ask them to check it.
    out = blindmod.money_decision(0.995, "£20", owner_present=False)
    assert out["action"] == "state"
    assert "£20" in out["text"]
    assert "While you were away" in out["text"]
    assert "check it when you can" in out["text"]


def test_unsure_owner_present_asks_and_never_states_a_value():
    out = blindmod.money_decision(0.5, "£20", owner_present=True)
    assert out["action"] == "ask"
    assert "£20" not in out["text"]
    assert "won't guess" in out["text"]


def test_unsure_nobody_around_refuses_rather_than_guessing():
    # Below 99% with nobody to ask, the mode refuses plainly
    # — a money mode that guesses is dangerous.
    out = blindmod.money_decision(0.5, "£20", owner_present=False)
    assert out["action"] == "refuse"
    assert "£20" not in out["text"]
    assert "won't guess" in out["text"]


def test_no_confidence_at_all_refuses_plainly():
    out = blindmod.money_decision(None, "£20", owner_present=True)
    assert out["action"] == "refuse"
    assert "won't guess" in out["text"]


def test_no_engine_means_no_guess():
    out = blindmod.identify_banknote("some-note.png", engine=None)
    assert out["ok"] is False
    assert "No banknote engine" in out["text"]
    assert "will not guess" in out["text"]


def test_money_mode_with_stubbed_engine():
    def _engine(path):
        return {"confidence": 0.995, "value": "£20"}

    out = blindmod.money_mode("note.png", switches={"blind_modes": True},
                              owner_present=True, engine=_engine)
    assert out["ok"] is True
    assert out["action"] == "state"
    assert "£20" in out["text"]


def test_money_mode_stubbed_low_confidence_refuses():
    def _engine(path):
        return {"confidence": 0.4, "value": "£20"}

    out = blindmod.money_mode("note.png", switches={"blind_modes": True},
                              owner_present=False, engine=_engine)
    assert out["ok"] is False
    assert out["action"] == "refuse"
    assert "£20" not in out["text"]


def test_money_mode_blocked_when_blind_modes_off():
    def _engine(path):
        return {"confidence": 0.999, "value": "£20"}

    out = blindmod.money_mode("note.png", switches={"blind_modes": False},
                              engine=_engine)
    assert out["ok"] is False
    assert "OFF" in out["text"]


# --- Trusted people (Q61): trusted-people-only fallback -------

def test_trusted_people_start_empty(tmp_path):
    assert blindmod.load_trusted_people(base=str(tmp_path)) == []


def test_ask_a_human_with_nobody_set_up_offers_no_handoff(tmp_path):
    out = blindmod.ask_a_human("I need a person to check this",
                               base=str(tmp_path))
    assert out["ok"] is False
    assert out["person"] is None
    assert "no trusted person is set up yet" in out["text"].lower()
    assert "stranger" in out["text"].lower()


def test_ask_a_human_offers_the_trusted_person(tmp_path):
    blindmod.add_trusted_person("Violet", base=str(tmp_path))
    out = blindmod.ask_a_human("I need a person to check this",
                               base=str(tmp_path))
    assert out["ok"] is True
    assert out["person"] == "Violet"
    assert "Violet" in out["text"]
    assert "trusted-people list" in out["text"]


def test_trusted_people_add_and_remove(tmp_path):
    blindmod.add_trusted_person("Violet", base=str(tmp_path))
    blindmod.add_trusted_person("Violet", base=str(tmp_path))
    assert blindmod.load_trusted_people(base=str(tmp_path)) == \
        ["Violet"]
    blindmod.remove_trusted_person("Violet", base=str(tmp_path))
    assert blindmod.load_trusted_people(base=str(tmp_path)) == []


def test_face_count_is_count_only_and_refuses_without_detector(tmp_path):
    # This PC's OpenCV has no face detector, so the count
    # refuses plainly — no detector, no count, and no guess.
    out = blindmod.count_people("tests/fixtures/colours.png",
                                switches={"blind_modes": True})
    assert out["ok"] is False
    assert out["count"] is None
    assert "No face detector" in out["text"]


def test_face_count_with_stubbed_detector_is_a_count_never_a_name():
    def _three(img):
        return 3

    out = blindmod.count_people("tests/fixtures/colours.png",
                                switches={"blind_modes": True},
                                detector=_three)
    assert out["ok"] is True
    assert out["count"] == 3
    assert "3 people" in out["text"]
    # A name is never part of a count.
    assert "Sam" not in out["text"] and "Violet" not in out["text"]
