"""Tests for tools/video_maker.py — the general video maker
(explainer, music video, slideshow). Mocked throughout: fake
script writer, fake narrator (sine WAV), fake picture slot
(PIL solid colour), fake tune slot (sine WAV), real ffmpeg
for one tiny render (the sandbox has ffmpeg 8.1.2). No
network, no model downloads, no live TTS. Never touches the
live videos/ folder — every test uses tmp_path as base.
"""

import json
import math
import struct
import subprocess
import time
import wave
from pathlib import Path

import pytest

from tools import video_maker as videomod

FAKE_SCRIPT = (
    "Rainbows happen when sunlight hits raindrops. The light "
    "bends and splits into colours.\n\n"
    "Chart: Colours in a rainbow — red: 1, orange: 2, yellow: 3, "
    "green: 4, blue: 5.\n\n"
    "You see a rainbow when the sun is behind you and the rain "
    "is in front of you."
)


def _sine_wav(path, seconds=1.0, rate=22050, freq=440.0):
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    n = max(1, int(seconds * rate))
    frames = b"".join(struct.pack(
        "<h", int(0.4 * 32767 * math.sin(2 * math.pi * freq * i / rate)))
        for i in range(n))
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(frames)
    return out


def _solid_png(path, color=(40, 90, 140)):
    from PIL import Image
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1280, 720), color).save(str(out), format="PNG")
    return out


class FakeNarrator:
    """Narrator fake: one sine WAV per scene, 1.0 s each."""

    def __call__(self, text, out_path):
        _sine_wav(out_path, seconds=1.0)
        return {"ok": True, "path": str(out_path), "seconds": 1.0,
                "error": ""}


class FakeImageRunner:
    def __init__(self, fail=False):
        self.fail = fail
        self.seeds = []

    def generate(self, prompt, output_path, seed=None, size=512):
        if self.fail:
            return {"ok": False, "path": None, "seconds": None,
                    "error": "the picture slot is off in this test"}
        self.seeds.append(seed)
        _solid_png(output_path)
        return {"ok": True, "path": str(output_path), "seconds": 0.1,
                "error": "", "size": 512}


class FakeMusicRunner:
    def __init__(self, fail=False, seconds=2.0):
        self.fail = fail
        self.seconds = seconds

    def generate(self, prompt, output_path, duration_s=10):
        if self.fail:
            return {"ok": False, "path": None, "seconds": None,
                    "error": "the music slot is off in this test"}
        _sine_wav(output_path, seconds=self.seconds, rate=32000,
                  freq=330.0)
        return {"ok": True, "path": str(output_path),
                "seconds": 0.1, "error": "",
                "duration_s": self.seconds, "sample_rate": 32000}


def _fake_script_fn(prompt):
    return FAKE_SCRIPT


def _streams(mp4_path):
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type", "-of", "csv=p=0", str(mp4_path)],
        capture_output=True, text=True, timeout=30)
    return sorted(l.strip() for l in (proc.stdout or "").splitlines()
                  if l.strip())


# -- Request parsing ------------------------------------------------

def test_parse_explainer_music_slideshow():
    assert videomod.parse_video_request(
        "make a video explaining rainbows") == {
            "kind": "explainer", "topic": "rainbows"}
    assert videomod.parse_video_request(
        "make an explainer video explaining rainbows") == {
            "kind": "explainer", "topic": "rainbows"}
    assert videomod.parse_video_request(
        "make a music video for a rainy day") == {
            "kind": "music", "topic": "a rainy day"}
    assert videomod.parse_video_request(
        "make a slideshow of cats") == {
            "kind": "slideshow", "topic": "cats"}
    assert videomod.parse_video_request(
        "make a video of rainbows") == {
            "kind": "unclear", "topic": "rainbows"}
    assert videomod.parse_video_request(
        "make a video about rainbows") == {
            "kind": "unclear", "topic": "rainbows"}
    assert videomod.parse_video_request(
        "make a video") == {"kind": "ask_topic", "topic": ""}
    assert videomod.parse_video_request(
        "what is the weather") is None
    assert videomod.parse_video_request("") is None


def test_match_kind_word():
    assert videomod._match_kind_word("an explainer please") \
        == "explainer"
    assert videomod._match_kind_word("a music video") == "music"
    assert videomod._match_kind_word("a slideshow") == "slideshow"
    assert videomod._match_kind_word("pictures please") == "slideshow"
    assert videomod._match_kind_word("hello there") is None


def test_slugify():
    assert videomod.slugify("Rainbows! How Do They Work?") \
        == "rainbows-how-do-they-work"
    assert videomod.slugify("") == "video"


# -- Script ---------------------------------------------------------

def test_split_script_paragraphs_and_long_split():
    scenes = videomod.split_script(FAKE_SCRIPT)
    assert len(scenes) == 3
    assert scenes[0]["text"].startswith("Rainbows happen")
    assert scenes[1]["text"].startswith("Chart:")
    long_para = "One. Two. Three. Four. Five. Six. Seven."
    scenes = videomod.split_script(long_para)
    assert len(scenes) == 3  # 3 + 3 + 1 sentences
    assert all(len(s["text"].split(". ")) <= 3 for s in scenes)
    assert videomod.split_script("") == []
    assert videomod.split_script("   \n\n  ") == []


def test_split_script_caps_at_eight():
    script = "\n\n".join("Scene %d here." % i for i in range(12))
    assert len(videomod.split_script(script)) == 8


def test_script_prompt_labels_guesses():
    prompt = videomod.write_script_prompt("rainbows")
    assert "rainbows" in prompt
    assert "never state a guess as a fact" in prompt
    assert "Chart:" in prompt


def test_generate_script_no_brain_refuses():
    def _boom(prompt):
        raise RuntimeError("no brain loaded")

    res = videomod.generate_script("rainbows", generate_fn=_boom)
    assert res["ok"] is False
    assert "no brain" in res["error"].lower()
    assert videomod.generate_script("", generate_fn=_fake_script_fn)[
        "ok"] is False


# -- Visuals --------------------------------------------------------

def test_choose_visual_chart_and_picture():
    kind, data = videomod.choose_visual(
        "Chart: Rainfall — Jan: 12, Feb: 9, Mar: 4")
    assert kind == "chart"
    assert data["title"] == "Rainfall"
    assert len(data["points"]) == 3
    kind, prompt = videomod.choose_visual(
        "Rainbows happen when sunlight hits rain.")
    assert kind == "picture"
    assert "Rainbows" in prompt


def test_render_chart_and_title_card(tmp_path):
    chart_path = videomod.render_chart_png(
        {"points": [("a", 1.0), ("b", 2.0)], "title": "T",
         "error": None}, tmp_path / "chart.png")
    assert Path(chart_path).is_file()
    from PIL import Image
    assert Image.open(chart_path).size == (1280, 720)
    card = videomod.title_card_png(
        "A rainbow over the hills.", tmp_path / "card.png")
    assert Image.open(card).size == (1280, 720)


def test_make_scene_visual_picture_and_fallback(tmp_path):
    scene = {"text": "A rainbow over green hills.",
             "visual": "A rainbow over green hills."}
    res = videomod.make_scene_visual(
        scene, tmp_path / "s1.png",
        image_runner=FakeImageRunner())
    assert res["ok"] is True and res["kind"] == "picture"
    res = videomod.make_scene_visual(
        scene, tmp_path / "s2.png",
        image_runner=FakeImageRunner(fail=True))
    assert res["ok"] is True and res["kind"] == "title"
    assert "title card" in res["warning"]


# -- Sounds + mixing -------------------------------------------------

def test_synthesize_sounds(tmp_path):
    for kind in ("ding", "whoosh"):
        res = videomod.synthesize_sound(kind, tmp_path / (kind + ".wav"))
        assert res["ok"] is True
        with wave.open(res["path"], "rb") as wf:
            assert abs(wf.getnframes() / wf.getframerate() - 0.8) < 0.05
    res = videomod.synthesize_sound("door creak", tmp_path / "x.wav")
    assert res["ok"] is False


def test_mix_audio_narration_music_sfx(tmp_path):
    n1 = _sine_wav(tmp_path / "n1.wav", seconds=1.0)
    n2 = _sine_wav(tmp_path / "n2.wav", seconds=1.0, freq=550.0)
    music = _sine_wav(tmp_path / "m.wav", seconds=1.0, rate=32000)
    sfx = videomod.synthesize_sound("whoosh", tmp_path / "w.wav")
    res = videomod.mix_audio([str(n1), str(n2)], str(music),
                             [(1.0, sfx["path"])],
                             tmp_path / "mix.wav")
    assert res["ok"] is True
    assert abs(res["seconds"] - 2.0) < 0.05


def test_mix_audio_music_led_and_empty(tmp_path):
    music = _sine_wav(tmp_path / "m.wav", seconds=2.0, rate=32000)
    res = videomod.mix_audio([], str(music), [],
                             tmp_path / "mix.wav", music_led=True)
    assert res["ok"] is True
    assert abs(res["seconds"] - 2.0) < 0.05
    res = videomod.mix_audio([], None, [], tmp_path / "mix2.wav")
    assert res["ok"] is False
    assert "silent" in res["error"]


# -- ffmpeg ----------------------------------------------------------

def test_ffmpeg_present_in_sandbox():
    assert videomod.ffmpeg_path() is not None
    assert "ffmpeg" in videomod.ffmpeg_install_note().lower()


def test_ffmpeg_path_prefers_the_bundled_copy(monkeypatch):
    # V40.1 (Nov 24, 2026): the pack ships both ffmpeg binaries
    # hash-pinned in bin/ — the old code only looked on PATH, so
    # a machine with the bundled copy but no system ffmpeg still
    # reported it missing.
    monkeypatch.setattr(videomod.shutil, "which", lambda name: None)
    found = videomod.ffmpeg_path()
    assert found is not None
    assert found == str(videomod.BASE / "bin" / "ffmpeg")


def test_ffmpeg_note_names_the_bundled_copy():
    # V40.1: "never bundled" was wrong — the pack ships both
    # ffmpeg binaries. The note now says the bundled copy is
    # missing from this copy, and how to install one.
    note = videomod.ffmpeg_install_note()
    assert "never bundled" not in note
    assert "bundles a copy" in note
    assert "ffmpeg" in note.lower()


def test_render_video_missing_ffmpeg_refuses(tmp_path):
    img = _solid_png(tmp_path / "img.png")
    res = videomod.render_video([str(img)], [2.0], None,
                                tmp_path / "out.mp4", ffmpeg=False)
    assert res["ok"] is False
    assert "ffmpeg is not installed" in res["error"]
    assert not (tmp_path / "out.mp4").exists()


def test_render_video_real_tiny(tmp_path):
    img1 = _solid_png(tmp_path / "a.png", (40, 90, 140))
    img2 = _solid_png(tmp_path / "b.png", (140, 90, 40))
    audio = _sine_wav(tmp_path / "a.wav", seconds=2.0)
    res = videomod.render_video(
        [str(img1), str(img2)], [2.0, 2.0], str(audio),
        tmp_path / "out.mp4")
    assert res["ok"] is True, res.get("error")
    assert Path(res["path"]).is_file()
    assert _streams(res["path"]) == ["audio", "video"]


def test_render_video_silent_ok(tmp_path):
    img = _solid_png(tmp_path / "img.png")
    res = videomod.render_video([str(img)], [2.0], None,
                                tmp_path / "out.mp4")
    assert res["ok"] is True
    assert _streams(res["path"]) == ["video"]


# -- End to end (fakes + real ffmpeg) -------------------------------

def _allow_narration(monkeypatch):
    monkeypatch.setattr(videomod, "narration_available",
                        lambda: (True, "fake"))


def test_explainer_end_to_end(tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    res = videomod.make_video(
        "explainer", "rainbows", generate_fn=_fake_script_fn,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(seconds=2.0),
        narrator=FakeNarrator(), base=tmp_path)
    assert res["ok"] is True, res.get("error")
    assert Path(res["path"]).is_file()
    assert res["scenes"] == 3
    assert _streams(res["path"]) == ["audio", "video"]
    job = Path(res["job_dir"])
    assert (job / "script.txt").is_file()
    status = json.loads((job / "status.json").read_text())
    assert status["state"] == "done"
    assert res["path"].endswith("rainbows.mp4")
    assert "videos/rainbows-" in res["path"]


def test_explainer_narration_failure_refuses_no_mp4(
        tmp_path, monkeypatch):
    _allow_narration(monkeypatch)

    def _silent(text, out_path):
        return {"ok": False, "path": None, "seconds": None,
                "error": "no voice engine"}

    res = videomod.make_video(
        "explainer", "rainbows", generate_fn=_fake_script_fn,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(), narrator=_silent,
        base=tmp_path)
    assert res["ok"] is False
    assert "read aloud" in res["error"]
    assert list(Path(tmp_path).glob("videos/*/*.mp4")) == []


def test_explainer_ffmpeg_missing_refuses(tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    res = videomod.make_video(
        "explainer", "rainbows", generate_fn=_fake_script_fn,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(), narrator=FakeNarrator(),
        ffmpeg=False, base=tmp_path)
    assert res["ok"] is False
    assert "ffmpeg is not installed" in res["error"]


def test_explainer_no_brain_refuses(tmp_path, monkeypatch):
    _allow_narration(monkeypatch)

    def _boom(prompt):
        raise RuntimeError("no brain loaded")

    res = videomod.make_video(
        "explainer", "rainbows", generate_fn=_boom,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(), narrator=FakeNarrator(),
        base=tmp_path)
    assert res["ok"] is False
    assert "script" in res["error"].lower()


def test_gates_master_off(tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "switches.json").write_text(
        json.dumps({"master": False}))
    res = videomod.make_video(
        "explainer", "rainbows", generate_fn=_fake_script_fn,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(), narrator=FakeNarrator(),
        base=tmp_path)
    assert res["ok"] is False
    assert "Master switch" in res["error"]


def test_music_video_end_to_end_and_no_tune_refuses(tmp_path):
    res = videomod.make_video(
        "music", "a rainy day",
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(seconds=4.0),
        base=tmp_path, picture_count=2)
    assert res["ok"] is True, res.get("error")
    assert _streams(res["path"]) == ["audio", "video"]
    res = videomod.make_video(
        "music", "a rainy day",
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(fail=True),
        base=tmp_path, picture_count=2)
    assert res["ok"] is False
    assert "without music" in res["error"]
    res = videomod.make_video(
        "music", "a rainy day",
        image_runner=FakeImageRunner(fail=True),
        music_runner=FakeMusicRunner(seconds=4.0),
        base=tmp_path, picture_count=2)
    assert res["ok"] is False
    assert "no pictures" in res["error"]


def test_slideshow_silent_when_no_music(tmp_path):
    res = videomod.make_video(
        "slideshow", "cats", image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(fail=True),
        base=tmp_path, picture_count=2)
    assert res["ok"] is True, res.get("error")
    assert _streams(res["path"]) == ["video"]
    assert any("No music" in w for w in res["warnings"])
    res = videomod.make_video(
        "slideshow", "cats",
        image_runner=FakeImageRunner(fail=True),
        music_runner=FakeMusicRunner(), base=tmp_path,
        picture_count=2)
    assert res["ok"] is False
    assert "no pictures" in res["error"]


def test_picture_seeds_differ(tmp_path):
    runner = FakeImageRunner()
    videomod.make_video(
        "slideshow", "cats", image_runner=runner,
        music_runner=FakeMusicRunner(fail=True),
        base=tmp_path, picture_count=3)
    assert runner.seeds == [1, 2, 3]


def test_unknown_kind_refuses():
    res = videomod.make_video("documentary", "rainbows")
    assert res["ok"] is False
    assert "explainers" in res["error"]
    assert "music video" not in res["error"]


# -- Chat ------------------------------------------------------------

def test_chat_unclear_asks_and_pending_round_trip(
        tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    reply = videomod.handle_chat_turn(
        "make a video of rainbows", base=tmp_path)
    assert reply is not None
    assert "What kind of video" in reply
    assert "explainer" in reply
    assert "music video" not in reply
    assert "picture video" in reply
    assert videomod.load_pending(tmp_path) == {"topic": "rainbows"}
    reply = videomod.handle_chat_turn(
        "a music video please", base=tmp_path,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(seconds=4.0),
        picture_count=2)
    assert reply is not None
    assert "is ready" in reply
    assert videomod.load_pending(tmp_path) is None


def test_chat_never_mind_clears_pending(tmp_path):
    videomod.save_pending("rainbows", tmp_path)
    assert videomod.handle_chat_turn("never mind",
                                     base=tmp_path) is None
    assert videomod.load_pending(tmp_path) is None


def test_chat_fresh_request_beats_pending(tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    videomod.save_pending("rainbows", tmp_path)
    reply = videomod.handle_chat_turn(
        "make a slideshow of cats", base=tmp_path,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(fail=True),
        picture_count=2)
    assert reply is not None and "is ready" in reply
    assert videomod.load_pending(tmp_path) is None


def test_chat_not_a_video_request(tmp_path):
    assert videomod.handle_chat_turn("what is the weather",
                                     base=tmp_path) is None
    assert videomod.handle_chat_turn(
        "make a video", base=tmp_path) is not None
    assert "What should the video be about" in \
        videomod.handle_chat_turn("make a video", base=tmp_path)


# -- Background + listing --------------------------------------------

def test_background_returns_at_once_and_finishes(
        tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    started = videomod.make_video_background(
        "slideshow", "cats", image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(fail=True), base=tmp_path,
        picture_count=2)
    assert started["started"] is True
    assert Path(started["status_file"]).is_file()
    deadline = time.time() + 90
    while time.time() < deadline:
        st = videomod.job_status(started["job_dir"])
        if st.get("state") == "done":
            break
        time.sleep(0.5)
    else:
        pytest.fail("background render did not finish: %s" % st)
    assert Path(st["path"]).is_file()
    assert videomod.list_videos(tmp_path)
    assert videomod.jobs_status(tmp_path)[0]["state"] == "done"


def test_explain_wrapper_is_explainer(tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    res = videomod.explain(
        "rainbows", generate_fn=_fake_script_fn,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(seconds=2.0),
        narrator=FakeNarrator(), base=tmp_path)
    assert res["ok"] is True and res["kind"] == "explainer"
