"""Self-expression images (V26): Wren drawing a picture of
what it is thinking — the chat door (both talk paths), the
vivid gate, and every hard gate. The picture model is MOCKED
(a fake runner writes a file) — these tests prove the
WIRING, not the model. A real picture on a real machine is
device-gated to the owner's T430.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gui import chat as chatmod
from tools import forever_memory as fm
from tools import image_gen as imagemod
from tools import thinker_notebook as nbmod
from tools import thought_picture as tp


def _switches(tmp_path, **kw):
    sw = {"master": True, "image_gen": True}
    sw.update(kw)
    p = tmp_path / "self" / "switches.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sw), encoding="utf-8")
    return sw


class FakeRunner:
    def __init__(self):
        self.prompts = []

    def generate(self, prompt, out, **kw):
        self.prompts.append(prompt)
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"\x89PNG" + b"\x00" * 10)
        return {"ok": True, "path": out}


class FailingRunner:
    def generate(self, prompt, out, **kw):
        return {"ok": False, "path": None,
                "error": "the picture model failed to load"}


def _wonder(tmp_path, question):
    nbmod.add_wonder(question, "test",
                     path=str(tmp_path / "self" / "thinker_notes.json"))


# --- the ask ---------------------------------------------------------

def test_parse_show_thought_variants_and_topic(tmp_path):
    assert tp.parse_show_thought(
        "show me what you're thinking") == {"topic": None}
    assert tp.parse_show_thought(
        "can you draw what you're thinking about the garden "
        "please") == {"topic": "the garden"}
    assert tp.parse_show_thought(
        "paint what's on your mind") == {"topic": None}
    assert tp.parse_show_thought(
        "show me your thoughts about the beach") == {
            "topic": "the beach"}
    assert tp.parse_show_thought("hello") is None
    assert tp.parse_show_thought(
        "don't show me what you're thinking") is None
    assert tp.parse_show_thought(
        "draw me a picture of a cat") is None


def test_current_thought_is_oldest_wonder(tmp_path):
    assert tp.current_thought(str(tmp_path)) is None
    _wonder(tmp_path, "Is that cat in the garden yours?")
    _wonder(tmp_path, "Will the roses grow this year?")
    got = tp.current_thought(str(tmp_path))
    assert got["text"] == "Is that cat in the garden yours?"
    assert got["source"] == "wonder"


# --- the vivid gate --------------------------------------------------

def test_vivid_gate_vivid_vs_abstract():
    # HARD RULE (Bunny, Nov 15 ~16:33): the default is words
    # always — a picture happens only for a vivid, concrete
    # scene, and the gate fails closed toward words.
    assert tp.is_vivid("Is that cat in the garden yours?")
    assert tp.is_vivid("the sunset over the beach")
    assert tp.is_vivid("a red sunset over the sea")
    assert tp.is_vivid("a cat in the garden")
    # Abstract phrasing stays words-only even when it names
    # a thing — the picture would be of the wondering.
    assert not tp.is_vivid("I wonder whether the garden will grow")
    assert not tp.is_vivid(
        "I wonder whether the cat in the garden will come back")
    assert not tp.is_vivid("I wonder whether that was the right thing")
    assert not tp.is_vivid("What does it all mean?")
    assert not tp.is_vivid("Should I have said something different?")
    # One noun alone is half-formed, not a scene.
    assert not tp.is_vivid("the cat")
    assert not tp.is_vivid("the garden")
    assert not tp.is_vivid("cat garden")
    # A routine status statement stays words-only.
    assert not tp.is_vivid("the cat is on the desk again")
    assert not tp.is_vivid("the garden needs watering every day")
    assert not tp.is_vivid("")


# --- the hard gates --------------------------------------------------

def test_gate_image_off_master_off_owner_no(tmp_path):
    sw = _switches(tmp_path, image_gen=False)
    ok, code, _msg = tp.gate(sw, str(tmp_path))
    assert (ok, code) == (False, "image_off")
    sw = _switches(tmp_path, master=False)
    assert tp.gate(sw, str(tmp_path))[1] == "master_off"
    sw = _switches(tmp_path)
    tp.set_no_pictures(True, str(tmp_path))
    assert tp.gate(sw, str(tmp_path))[1] == "owner_no"
    tp.set_no_pictures(False, str(tmp_path))
    assert tp.gate(sw, str(tmp_path))[0] is True


def test_no_pictures_preference_turn(tmp_path):
    base = str(tmp_path)
    reply = tp.handle_picture_preference(
        "no pictures please", base)
    assert reply is not None and "no pictures" in reply.lower()
    assert tp.owner_said_no_pictures(base) is True
    reply = tp.handle_picture_preference(
        "pictures are ok again", base)
    assert reply is not None
    assert tp.owner_said_no_pictures(base) is False
    assert tp.handle_picture_preference("hello", base) is None


# --- drawing through the existing picture path -----------------------

def test_draw_thought_writes_file_and_marks_thought(tmp_path):
    sw = _switches(tmp_path)
    runner = FakeRunner()
    result = tp.draw_thought("a cat in the garden", switches=sw,
                             base=str(tmp_path), runner=runner,
                             thought_id=7)
    assert result["ok"] is True
    assert Path(result["path"]).exists()
    assert runner.prompts == ["a cat in the garden"]
    state = json.loads((tmp_path / "self"
                        / "thought_picture.json").read_text())
    assert state["last_drawn_thought_id"] == 7


def test_draw_thought_failure_never_breaks_the_turn(tmp_path):
    sw = _switches(tmp_path)
    result = tp.draw_thought("a cat in the garden", switches=sw,
                             base=str(tmp_path),
                             runner=FailingRunner())
    assert result["ok"] is False
    assert "failed to load" in result["error"]
    assert list((tmp_path / "runs").glob("*.png")) == []


def test_draw_thought_gate_refuses_before_any_picture(tmp_path):
    sw = _switches(tmp_path, image_gen=False)
    runner = FakeRunner()
    result = tp.draw_thought("a cat in the garden", switches=sw,
                             base=str(tmp_path), runner=runner)
    assert result["ok"] is False
    assert result["reason"] == "image_off"
    assert runner.prompts == []
    assert list((tmp_path / "runs").glob("*.png")) == []


# --- proactive showing ------------------------------------------------

def _thought(**kw):
    t = {"source": "notebook", "text": "",
         "topic": "", "thought_id": 1}
    t.update(kw)
    return t


def test_maybe_draw_vivid_wonder_draws_abstract_does_not(tmp_path):
    sw = _switches(tmp_path)
    runner = FakeRunner()
    vivid = _thought(text="I was thinking — is that cat in the "
                          "garden yours?",
                     topic="Is that cat in the garden yours?")
    got = tp.maybe_draw_for_release(vivid, switches=sw,
                                    base=str(tmp_path), runner=runner)
    assert got is not None and got["ok"] is True
    assert Path(got["path"]).exists()
    # The same thought is never drawn twice.
    assert tp.maybe_draw_for_release(
        vivid, switches=sw, base=str(tmp_path),
        runner=runner) is None
    abstract = _thought(
        text="I was wondering whether that was the right thing",
        topic="I wonder whether that was the right thing",
        thought_id=2)
    assert tp.maybe_draw_for_release(
        abstract, switches=sw, base=str(tmp_path),
        runner=runner) is None
    assert len(runner.prompts) == 1


def test_maybe_draw_only_notebook_wonders_and_only_when_gates_hold(
        tmp_path):
    sw = _switches(tmp_path)
    runner = FakeRunner()
    other = _thought(source="stream",
                     text="a cat in the garden",
                     topic="a cat in the garden")
    assert tp.maybe_draw_for_release(
        other, switches=sw, base=str(tmp_path),
        runner=runner) is None
    sw_off = _switches(tmp_path, image_gen=False)
    vivid = _thought(text="a cat in the garden",
                     topic="a cat in the garden", thought_id=9)
    assert tp.maybe_draw_for_release(
        vivid, switches=sw_off, base=str(tmp_path),
        runner=runner) is None
    assert runner.prompts == []


# --- the chat door, module level --------------------------------------

def test_thought_door_switch_off_refuses_and_offers(tmp_path,
                                                    monkeypatch):
    sw = {"master": True, "image_gen": False}
    runner = FakeRunner()
    monkeypatch.setattr(imagemod, "get_image_runner",
                        lambda: runner)
    reply = imagemod.handle_chat_turn(
        "show me what you're thinking please",
        switches=sw, base=str(tmp_path))
    assert reply is not None
    assert "Pictures switch is off" in reply
    assert "turn on" in reply.lower()
    assert runner.prompts == []
    assert list((tmp_path / "runs").glob("*.png")) == []


def test_thought_door_draws_current_thought(tmp_path, monkeypatch):
    _switches(tmp_path)
    _wonder(tmp_path, "Is that cat in the garden yours?")
    runner = FakeRunner()
    monkeypatch.setattr(imagemod, "get_image_runner",
                        lambda: runner)
    reply = imagemod.handle_chat_turn(
        "show me what you're thinking",
        switches={"master": True, "image_gen": True},
        base=str(tmp_path), runner=runner)
    assert reply is not None
    assert "impression" in reply.lower()
    assert "Picture saved to" in reply
    path = reply.rsplit("Picture saved to ", 1)[-1].rstrip(".")
    assert Path(path).exists()
    assert "cat in the garden" in runner.prompts[0].lower()


def test_thought_door_named_topic_garden(tmp_path, monkeypatch):
    _switches(tmp_path)
    runner = FakeRunner()
    monkeypatch.setattr(imagemod, "get_image_runner",
                        lambda: runner)
    reply = imagemod.handle_chat_turn(
        "draw what you're thinking about the garden",
        switches={"master": True, "image_gen": True},
        base=str(tmp_path), runner=runner)
    assert reply is not None and "Picture saved to" in reply
    assert runner.prompts == ["the garden"]
    assert list((tmp_path / "runs").glob("*.png")) != []


def test_thought_door_hard_gates(tmp_path, monkeypatch):
    runner = FakeRunner()
    monkeypatch.setattr(imagemod, "get_image_runner",
                        lambda: runner)
    # The door draws and answers with the picture.
    reply = imagemod.handle_chat_turn(
        "show me what you're thinking",
        switches={"master": True, "image_gen": True},
        base=str(tmp_path), runner=runner)
    assert reply is not None
    # Master off: plain, no picture.
    reply = imagemod.handle_chat_turn(
        "show me what you're thinking",
        switches={"master": False, "image_gen": True},
        base=str(tmp_path), runner=runner)
    assert reply is not None and "master" in reply.lower()
    # Owner said no: words only, no picture.
    _switches(tmp_path)
    tp.set_no_pictures(True, str(tmp_path))
    _wonder(tmp_path, "Is that cat in the garden yours?")
    reply = imagemod.handle_chat_turn(
        "show me what you're thinking",
        switches={"master": True, "image_gen": True},
        base=str(tmp_path), runner=runner)
    assert reply is not None
    assert "no pictures" in reply.lower()
    assert "cat in the garden" in reply.lower()
    assert runner.prompts == []
    # Negation is not the ask.
    assert imagemod.handle_chat_turn(
        "don't show me what you're thinking",
        switches={"master": True, "image_gen": True},
        base=str(tmp_path), runner=runner) is None


def test_thought_door_no_thought_yet_and_failed_picture(tmp_path,
                                                        monkeypatch):
    _switches(tmp_path)
    runner = FakeRunner()
    monkeypatch.setattr(imagemod, "get_image_runner",
                        lambda: runner)
    reply = imagemod.handle_chat_turn(
        "show me what you're thinking",
        switches={"master": True, "image_gen": True},
        base=str(tmp_path), runner=runner)
    assert reply is not None
    assert "don't have a particular thought" in reply
    assert runner.prompts == []
    _wonder(tmp_path, "Is that cat in the garden yours?")
    reply = imagemod.handle_chat_turn(
        "show me what you're thinking",
        switches={"master": True, "image_gen": True},
        base=str(tmp_path), runner=FailingRunner())
    assert reply is not None
    assert "could not draw" in reply.lower()
    assert "in words" in reply.lower()
    assert "cat in the garden" in reply.lower()


def test_thought_door_no_pictures_turn_records_it(tmp_path):
    reply = imagemod.handle_chat_turn(
        "no pictures please", switches={"master": True},
        base=str(tmp_path))
    assert reply is not None and "no pictures" in reply.lower()
    assert tp.owner_said_no_pictures(str(tmp_path)) is True


# --- the chat door, through the real GUI talk path --------------------

def _gui_paths(tmp_path):
    sw = tmp_path / "switches.json"
    sw.write_text(json.dumps(
        {"master": True, "image_gen": True}), encoding="utf-8")
    return {"store": str(tmp_path / "self" / "memories.json"),
            "corrections": str(tmp_path / "self" / "corrections.json"),
            "people": str(tmp_path / "self" / "people.json"),
            "profile": str(tmp_path / "self" / "profile.json"),
            "chat_log": str(tmp_path / "runs" / "chat.jsonl"),
            "switches": str(sw),
            "proactive_state": str(tmp_path / "proactive_state.json")}


def test_thought_door_through_gui_talk_path(tmp_path, monkeypatch):
    _wonder(tmp_path, "Is that cat in the garden yours?")
    runner = FakeRunner()
    monkeypatch.setattr(imagemod, "get_image_runner",
                        lambda: runner)
    result = chatmod.chat_turn(
        "show me what you're thinking please",
        paths=_gui_paths(tmp_path))
    assert result["ok"] is True
    assert "impression" in result["reply"].lower()
    assert "Picture saved to" in result["reply"]
    assert list((tmp_path / "runs").glob("*.png")) != []


def test_thought_door_through_cli_talk_path(tmp_path, monkeypatch):
    import main as mainmod
    _wonder(tmp_path, "Is that cat in the garden yours?")
    runner = FakeRunner()
    monkeypatch.setattr(imagemod, "get_image_runner",
                        lambda: runner)
    # The CLI inner door draws into the CLI tree (BASE) — point
    # it at the tmp tree so the test never touches the live one.
    monkeypatch.setattr(mainmod, "BASE", tmp_path)
    reply = mainmod._handle_command_turn_inner(
        "draw what you're thinking about the garden",
        fm.empty_store(), fm.empty_people(), {}, "2026-11-15",
        {"master": True, "image_gen": True})
    assert reply is not None
    assert "impression" in reply.lower()
    assert "Picture saved to" in reply
    assert runner.prompts == ["the garden"]


def test_features_file_still_95_headings_and_names_showing():
    # 96 before the Private Mode removal (Nov 24) took its
    # section out of SWITCHES_AND_FEATURES.md; 95 since.
    text = (Path(__file__).resolve().parent.parent
            / "SWITCHES_AND_FEATURES.md").read_text(encoding="utf-8")
    assert text.count("### ") == 95
    flat = " ".join(text.split())
    assert "show me what you're thinking" in flat
    assert "an impression of that thought" in flat
