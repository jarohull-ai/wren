"""Stage 3 S3-8 — NVDA bridge (tools/nvda.py).

Read-only first: "what is on screen, in words?" is answered
from a supplied accessibility tree, never from a guess. The
actions are keyboard navigation keys only, OFF per app until
the owner opts that app in, and every action is announced.
On this (Linux) machine the live bridge is honestly
unavailable — the tests prove the mechanism with a faked
tree and stub executor/announcer, and prove the refusal
without them.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import nvda  # noqa: E402

TREE = [
    {"role": "button", "name": "Send"},
    {"role": "edit", "name": "Message", "value": ""},
    {"role": "button", "name": "Listen"},
    {"role": "text", "name": "Hello — ask anything."},
    {"role": "button"},  # unlabelled: never given a name
]


def test_read_screen_describes_only_what_the_tree_holds():
    out = nvda.read_screen(tree=TREE)
    assert out["ok"] is True
    assert out["controls"] == 5
    assert "Button: Send" in out["text"]
    assert "Edit box: Message" in out["text"]
    assert "Button: Listen" in out["text"]
    assert "Text: Hello" in out["text"]
    # The unlabelled button is described as unlabelled —
    # never given a name it does not have.
    assert "Unlabelled button" in out["text"]
    assert "Cancel" not in out["text"]
    assert "Delete" not in out["text"]


def test_read_screen_empty_tree_says_so_plainly():
    out = nvda.read_screen(tree=[])
    assert out["ok"] is True
    assert out["controls"] == 0
    assert "Nothing on screen" in out["text"]


def test_read_screen_live_refused_plainly_off_windows(tmp_path):
    # No tree supplied, no provider: the live read is
    # refused, not guessed — on this Linux machine.
    out = nvda.read_screen()
    assert out["ok"] is False
    assert out["controls"] == 0
    assert "Windows" in out["text"]


def test_read_screen_provider_failure_is_a_refusal_not_a_guess():
    def _boom():
        raise RuntimeError("uia walk broke")

    out = nvda.read_screen(tree_provider=_boom)
    assert out["ok"] is False
    assert "nothing was described" in out["text"].lower()


def test_available_is_false_off_windows_with_plain_reason():
    ok, reason = nvda.available()
    assert ok is False
    assert "Windows" in reason


def test_action_set_is_navigation_keys_only():
    assert "Tab" in nvda.NVDA_ACTIONS
    assert "Enter" in nvda.NVDA_ACTIONS
    assert "ArrowDown" in nvda.NVDA_ACTIONS
    assert "Escape" in nvda.NVDA_ACTIONS
    # No clicking, no typed text, no paste, no launch.
    for banned in ("Click", "Type", "Paste", "Run", "Delete",
                   "Backspace", "F5"):
        assert banned not in nvda.NVDA_ACTIONS


def test_action_without_opt_in_is_refused_and_nothing_pressed():
    pressed = []
    out = nvda.perform_action(
        "Notepad", "Tab", opt_in=set(),
        executor=lambda a, app: pressed.append((a, app)))
    assert out["ok"] is False
    assert "not opted in" in out["text"]
    assert pressed == []


def test_action_with_opt_in_presses_and_announces():
    pressed = []
    said = []
    out = nvda.perform_action(
        "Notepad", "Tab", opt_in={"Notepad"},
        executor=lambda a, app: pressed.append((a, app)),
        announcer=lambda text: said.append(text))
    assert out["ok"] is True
    assert pressed == [("Tab", "Notepad")]
    assert out["announced"] is True
    assert said == ["Pressed Tab in Notepad."]
    assert "Pressed Tab in Notepad." in out["text"]


def test_unknown_action_is_refused_even_when_opted_in():
    pressed = []
    out = nvda.perform_action(
        "Notepad", "Click", opt_in={"Notepad"},
        executor=lambda a, app: pressed.append((a, app)))
    assert out["ok"] is False
    assert pressed == []


def test_action_without_executor_is_refused_not_pretended():
    out = nvda.perform_action("Notepad", "Tab",
                              opt_in={"Notepad"})
    assert out["ok"] is False
    assert "not pressed" in out["text"]


def test_executor_failure_is_a_plain_refusal():
    def _boom(action, app):
        raise RuntimeError("key sender broke")

    out = nvda.perform_action("Notepad", "Tab",
                              opt_in={"Notepad"}, executor=_boom)
    assert out["ok"] is False
    assert "did not go through" in out["text"]


def test_opt_in_round_trip_starts_empty(tmp_path):
    path = tmp_path / "nvda_opt_in.json"
    assert nvda.load_opt_in(path) == set()
    nvda.opt_in_app("Notepad", path)
    assert nvda.is_opted_in("Notepad", nvda.load_opt_in(path))
    assert not nvda.is_opted_in("Word", nvda.load_opt_in(path))
    nvda.opt_out_app("Notepad", path)
    assert nvda.load_opt_in(path) == set()


def test_status_text_names_the_action_shape():
    text = nvda.status_text()
    assert "read-only" in text.lower() or "Read:" in text
    assert "No app is opted in" in text
    assert "Tab" in text
