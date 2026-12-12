"""Self-expression tunes (V40.10, Gate 5): Wren making a
tune about what it is thinking or feeling — the feeling
gate, every hard gate, and the release hook. The music model
is MOCKED (a fake runner writes a file) — these tests prove
the WIRING, not the model. A real tune on a real machine is
device-gated to the owner's T430. MusicGen-small is
instrumental only — never a song with words."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import thought_picture as tp
from tools import thought_tune as tt


def _switches(tmp_path, **kw):
    sw = {"master": True, "music_gen": True}
    sw.update(kw)
    p = tmp_path / "self" / "switches.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sw), encoding="utf-8")
    return sw


class FakeRunner:
    def __init__(self):
        self.prompts = []

    def generate(self, prompt, out, duration_s=10, **kw):
        self.prompts.append(prompt)
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"RIFF" + b"\x00" * 10)
        return {"ok": True, "path": out}


class FailingRunner:
    def generate(self, prompt, out, duration_s=10, **kw):
        return {"ok": False, "path": None,
                "error": "the music model failed to load"}


def _thought(**kw):
    t = {"source": "notebook", "text": "",
         "topic": "", "thought_id": 1}
    t.update(kw)
    return t


# --- the feeling gate --------------------------------------------------


def test_feelingful_gate_feeling_vs_abstract():
    assert tt.is_feelingful(
        "I am so happy about the garden today, it feels "
        "like summer") is True
    assert tt.is_feelingful(
        "I miss Violet and the garden feels empty without "
        "her") is True
    # No feeling word: words only.
    assert tt.is_feelingful(
        "The cat is in the garden again today") is False
    # Abstract musing, even with a feeling word: words only.
    assert tt.is_feelingful(
        "I wonder whether being happy means anything at all "
        "in the end") is False
    # Too short: words only.
    assert tt.is_feelingful("So happy") is False


def test_gate_music_off_master_off_owner_no(tmp_path):
    sw = _switches(tmp_path, music_gen=False)
    ok, code, _msg = tt.gate(switches=sw, base=str(tmp_path))
    assert (ok, code) == (False, "music_off")
    sw = _switches(tmp_path, master=False)
    ok, code, _msg = tt.gate(switches=sw, base=str(tmp_path))
    assert (ok, code) == (False, "master_off")
    sw = _switches(tmp_path)
    tt.set_no_music(True, base=str(tmp_path))
    ok, code, _msg = tt.gate(switches=sw, base=str(tmp_path))
    assert (ok, code) == (False, "owner_no")
    tt.set_no_music(False, base=str(tmp_path))
    ok, code, _msg = tt.gate(switches=sw, base=str(tmp_path))
    assert (ok, code) == (True, "")


def test_no_music_preference_turn(tmp_path):
    assert tt.handle_music_preference(
        "no music please", base=str(tmp_path)) is not None
    assert tt.owner_said_no_music(base=str(tmp_path)) is True
    assert tt.handle_music_preference(
        "music is ok again", base=str(tmp_path)) is not None
    assert tt.owner_said_no_music(base=str(tmp_path)) is False
    assert tt.handle_music_preference(
        "make me some music", base=str(tmp_path)) is None


# --- making a tune -----------------------------------------------------


def test_make_tune_writes_file_and_marks_thought(tmp_path):
    sw = _switches(tmp_path)
    runner = FakeRunner()
    result = tt.make_tune("I am so happy about the garden today",
                          switches=sw, base=str(tmp_path),
                          runner=runner, thought_id=7)
    assert result["ok"] is True
    assert Path(result["path"]).exists()
    assert result["path"].endswith(".wav")
    assert runner.prompts == ["I am so happy about the garden today"]
    state = json.loads((tmp_path / "self"
                        / "thought_tune.json").read_text())
    assert state["last_tuned_thought_id"] == 7


def test_make_tune_failure_never_breaks_the_turn(tmp_path):
    sw = _switches(tmp_path)
    result = tt.make_tune("I am so happy about the garden today",
                          switches=sw, base=str(tmp_path),
                          runner=FailingRunner())
    assert result["ok"] is False
    assert "failed to load" in result["error"]
    assert list((tmp_path / "runs").glob("*.wav")) == []


def test_make_tune_gate_refuses_before_any_tune(tmp_path):
    sw = _switches(tmp_path, music_gen=False)
    runner = FakeRunner()
    result = tt.make_tune("I am so happy about the garden today",
                          switches=sw, base=str(tmp_path),
                          runner=runner)
    assert result["ok"] is False
    assert result["reason"] == "music_off"
    assert runner.prompts == []
    assert list((tmp_path / "runs").glob("*.wav")) == []


def test_tune_line_is_instrumental_never_a_song(tmp_path):
    line = tt.tune_line("I am so happy about the garden today",
                        "/tmp/thought-tune-1.wav")
    assert "instrumental" in line
    assert "not a song with words" in line


# --- proactive music ---------------------------------------------------


def test_maybe_tune_feelingful_wonder_tunes_abstract_does_not(tmp_path):
    sw = _switches(tmp_path)
    runner = FakeRunner()
    feelingful = _thought(
        text="I am so happy about the garden today, it feels "
             "like summer",
        topic="I am so happy about the garden today")
    got = tt.maybe_tune_for_release(
        feelingful, switches=sw, base=str(tmp_path), runner=runner)
    assert got is not None and got["ok"] is True
    assert Path(got["path"]).exists()
    # The same thought is never tuned twice.
    assert tt.maybe_tune_for_release(
        feelingful, switches=sw, base=str(tmp_path),
        runner=runner) is None
    abstract = _thought(
        text="I was wondering whether that was the right thing",
        topic="I wonder whether that was the right thing",
        thought_id=2)
    assert tt.maybe_tune_for_release(
        abstract, switches=sw, base=str(tmp_path),
        runner=runner) is None
    assert len(runner.prompts) == 1


def test_maybe_tune_only_notebook_or_feeling_and_only_when_gates_hold(
        tmp_path):
    sw = _switches(tmp_path)
    runner = FakeRunner()
    # A thought from anywhere else, with no feeling marked:
    # words only.
    other = _thought(source="stream",
                     text="I am so happy about the garden today",
                     topic="I am so happy about the garden today")
    assert tt.maybe_tune_for_release(
        other, switches=sw, base=str(tmp_path),
        runner=runner) is None
    # The same thought WITH a feeling marked: Wren wants to
    # express this feeling — it tunes.
    other["feeling"] = "happy"
    got = tt.maybe_tune_for_release(
        other, switches=sw, base=str(tmp_path),
        runner=runner)
    assert got is not None and got["ok"] is True
    sw_off = _switches(tmp_path, music_gen=False)
    vivid = _thought(
        text="I am so happy about the garden today",
        topic="I am so happy about the garden today",
        thought_id=9)
    assert tt.maybe_tune_for_release(
        vivid, switches=sw_off, base=str(tmp_path),
        runner=runner) is None
    assert len(runner.prompts) == 1


# --- pictures: the feeling trigger (Gate 5) ----------------------------


def test_picture_trigger_feeling_thought_draws(tmp_path):
    # V40.10, Gate 5: pictures are no longer vivid-wonder
    # only — a thought Wren wants to express a feeling about
    # draws too, when it is vivid.
    sw = {"master": True, "image_gen": True}
    p = tmp_path / "self" / "switches.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sw), encoding="utf-8")
    runner = FakeRunner()

    class _PicRunner:
        def __init__(self):
            self.prompts = []

        def generate(self, prompt, out, **kw):
            self.prompts.append(prompt)
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_bytes(b"\x89PNG" + b"\x00" * 10)
            return {"ok": True, "path": out}

    pic_runner = _PicRunner()
    thought = {"source": "stream",
               "text": "I was thinking — is that cat in the "
                       "garden yours?",
               "topic": "Is that cat in the garden yours?",
               "feeling": "happy", "thought_id": 5}
    got = tp.maybe_draw_for_release(
        thought, switches=sw, base=str(tmp_path),
        runner=pic_runner)
    assert got is not None and got["ok"] is True
    assert Path(got["path"]).exists()
    # The same thought from anywhere else, with NO feeling
    # marked, is still words only.
    plain = {"source": "stream",
             "text": "a cat in the garden",
             "topic": "a cat in the garden", "thought_id": 6}
    assert tp.maybe_draw_for_release(
        plain, switches=sw, base=str(tmp_path),
        runner=pic_runner) is None
    assert len(pic_runner.prompts) == 1
