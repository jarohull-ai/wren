"""Tests for tools/music_listen.py — the music listener (CLAP,
music-tuned, big FP32 ONNX).

Mocked throughout: fake ONNX sessions (fixed embeddings),
fake tokenizer, fake audio windows. No real model, no real
audio, no downloads, no network. Never touches the live
models/ folder — every test uses tmp_path as base.
"""

import math
from pathlib import Path

import numpy as np
import pytest

from tools import music_listen as listenmod

SWITCHES_ON = {"master": True}


def _sine(seconds=0.5, freq=440.0, rate=48000, amp=0.5):
    return [amp * math.sin(2 * math.pi * freq * i / rate)
            for i in range(int(seconds * rate))]


class FakeAudioSession:
    """Audio encoder fake: the audio embedding is the first
    basis vector, so a label's cosine is exactly the first
    component of its text embedding."""

    def run(self, outputs, inputs):
        return [np.array([[1.0] + [0.0] * 511], dtype=np.float32)]


class FakeTextSession:
    """Text encoder fake: ``cosines`` is one cosine per label
    row, in the order score_audio embeds them (genres, moods,
    instruments, then extras). Row i is a unit vector whose
    first component is cosines[i]."""

    def __init__(self, cosines):
        self.cosines = list(cosines)

    def run(self, outputs, inputs):
        n = int(inputs["input_ids"].shape[0])
        assert n == len(self.cosines), (
            "fake text session got %d rows, expected %d"
            % (n, len(self.cosines)))
        rows = []
        for cos in self.cosines:
            cos = max(-1.0, min(1.0, cos))
            rows.append([cos, math.sqrt(max(0.0, 1.0 - cos * cos))]
                        + [0.0] * 510)
        return [np.array(rows, dtype=np.float32)]


class FakeTokenizer:
    """Tokenizer fake: every phrase is three tokens. The fake
    text session ignores the ids, so any fixed shape works."""

    def encode(self, text):
        return [0, 7, 2], [1, 1, 1]


def _sessions(cosines):
    return (FakeAudioSession(), FakeTextSession(cosines))


def _cosines(genre=None, mood=None, instruments=None, extra=()):
    """Cosine list in score_audio order: 10 genres, 6 moods,
    8 instruments, then extras. Each arg is a dict of
    index -> cosine (indexes into the fixed label lists)."""
    out = [0.10] * 10 + [0.15] * 6 + [0.10] * 8
    for idx, cos in (genre or {}).items():
        out[idx] = cos
    for idx, cos in (mood or {}).items():
        out[10 + idx] = cos
    for idx, cos in (instruments or {}).items():
        out[16 + idx] = cos
    out.extend(extra)
    return out


def _fake_model_dir(tmp_path):
    """All eight listener model files present (empty bytes) —
    enough for model_status() to pass, so a listen can
    proceed to capture/scoring with injected fakes."""
    mdir = tmp_path / "models" / "larger_clap_music"
    for rel in (listenmod.AUDIO_MODEL_FILE, listenmod.TEXT_MODEL_FILE) \
            + listenmod.TOKENIZER_FILES:
        path = mdir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake")
    return mdir


# --- Request parsing ---

def test_parse_listen_request_matches():
    assert listenmod.parse_listen_request(
        "what's this song like?") == ("describe", None)
    assert listenmod.parse_listen_request(
        "What kind of music is this?") == ("describe", None)
    assert listenmod.parse_listen_request(
        "what's playing?") == ("describe", None)
    assert listenmod.parse_listen_request(
        "what am I listening to?") == ("describe", None)
    assert listenmod.parse_listen_request(
        "is there piano in this?") == ("instrument", "piano")
    assert listenmod.parse_listen_request(
        "is there a saxophone in this song?") == (
        "instrument", "saxophone")
    assert listenmod.parse_listen_request(
        "listen to this song and tell me what it's like") == (
        "describe", None)
    assert listenmod.parse_listen_request(
        "what is this song called?") == ("name", None)
    assert listenmod.parse_listen_request(
        "who sings this?") == ("name", None)


def test_parse_listen_request_misses_generation_and_chat():
    # Generation asks never match — this is listening only.
    assert listenmod.parse_listen_request("make a tune") is None
    assert listenmod.parse_listen_request(
        "make me a song about rainbows") is None
    assert listenmod.parse_listen_request("play some music") is None
    assert listenmod.parse_listen_request(
        "make a music video for cats") is None
    # "listen to this" on its own is a request to play, not a
    # question about what is playing.
    assert listenmod.parse_listen_request(
        "listen to this song") is None
    assert listenmod.parse_listen_request(
        "what song should I listen to?") is None
    assert listenmod.parse_listen_request(
        "hello, how are you?") is None
    assert listenmod.parse_listen_request("") is None


# --- Tokenizer ---

def _fake_tokenizer_dir(tmp_path):
    mdir = tmp_path / "larger_clap_music"
    mdir.mkdir(parents=True)
    vocab = {"<s>": 0, "<pad>": 1, "</s>": 2}
    for i, ch in enumerate("rockmusicĠ"):
        vocab[ch] = 10 + i
    (mdir / "vocab.json").write_text(
        __import__("json").dumps(vocab), encoding="utf-8")
    (mdir / "merges.txt").write_text(
        "#version: 0.2\n", encoding="utf-8")
    return mdir


def test_bpe_tokenizer_encodes_a_label(tmp_path):
    mdir = _fake_tokenizer_dir(tmp_path)
    tok = listenmod._BPETokenizer.from_dir(mdir)
    ids, mask = tok.encode("rock music")
    # <s> rock (single chars, no merges) Ġ m u s i c </s>
    assert ids[0] == 0 and ids[-1] == 2
    assert len(ids) == 12
    assert mask == [1] * len(ids)


def test_bpe_tokenizer_applies_merges(tmp_path):
    mdir = _fake_tokenizer_dir(tmp_path)
    vocab = __import__("json").loads(
        (mdir / "vocab.json").read_text(encoding="utf-8"))
    vocab["ro"] = 99
    (mdir / "vocab.json").write_text(
        __import__("json").dumps(vocab), encoding="utf-8")
    (mdir / "merges.txt").write_text(
        "#version: 0.2\nr o\n", encoding="utf-8")
    tok = listenmod._BPETokenizer.from_dir(mdir)
    ids, _mask = tok.encode("rock")
    # "ro" merged: <s> ro c k </s> — one id fewer than unmerged.
    assert ids == [0, 99, vocab["c"], vocab["k"], 2]


# --- Features ---

def test_log_mel_features_shape_and_finite():
    frames = listenmod.log_mel_features(_sine(seconds=1.0))
    assert len(frames) == 101
    assert all(len(f) == 64 for f in frames)
    assert all(math.isfinite(v) for f in frames for v in f)
    assert listenmod.log_mel_features([]) == []
    assert listenmod.log_mel_features([0.0]) == []


# --- Scoring ---

def test_score_audio_returns_top3_with_scores():
    cos = _cosines(genre={0: 0.45, 1: 0.30},
                   mood={0: 0.40},
                   instruments={1: 0.50, 0: 0.35, 2: 0.30})
    result = listenmod.score_audio(
        _sine(), sessions=_sessions(cos), tokenizer=FakeTokenizer())
    assert result["genre"][0][0] == "rock"
    assert result["genre"][0][1] == pytest.approx(0.45)
    assert result["mood"][0][0] == "happy"
    assert result["instruments"][0][0] == "guitar"
    assert result["instruments"][1][0] == "piano"
    for kind in ("genre", "mood", "instruments"):
        probs = [p for _k, _c, p in result[kind]]
        assert sum(probs) == pytest.approx(1.0)
    assert result["frames"] > 0
    assert result["silent"] is False


def test_score_audio_extra_label_reports_rank():
    # "saxophone" is not in the fixed eight — it is scored
    # free-form and reported with its rank among instruments.
    cos = _cosines(instruments={1: 0.50, 0: 0.35}, extra=[0.20])
    result = listenmod.score_audio(
        _sine(), sessions=_sessions(cos), tokenizer=FakeTokenizer(),
        extra_labels=[("instruments", "saxophone", "saxophone")])
    key, c, _p, rank = result["asked"]
    assert key == "saxophone"
    assert c == pytest.approx(0.20)
    assert rank == 3


# --- Rendering ---

def _result(genre_top=("rock", 0.45), mood_top=("happy", 0.40),
            instruments_top=(("guitar", 0.50), ("piano", 0.35))):
    genre = [(genre_top[0], genre_top[1], 0.6),
             ("pop", 0.20, 0.1)]
    mood = [(mood_top[0], mood_top[1], 0.6), ("sad", 0.15, 0.1)]
    inst = [(k, c, 0.5) for k, c in instruments_top]
    inst.append(("drums", 0.10, 0.05))
    return {"genre": genre, "mood": mood, "instruments": inst,
            "asked": None, "frames": 101, "silent": False}


def test_render_describe_hedges_each_kind():
    text = listenmod.render_result(_result(), "describe")
    assert "rock" in text
    assert "guitar" in text
    assert "happy" in text
    # No bare certainty: the answer hedges, it never states
    # one word as if it were a fact.
    assert "Sounds like rock" in text
    assert "this IS rock" not in text


def test_render_close_scores_says_or():
    result = _result(genre_top=("rock", 0.45))
    result["genre"][1] = ("pop", 0.44, 0.3)
    text = listenmod.render_result(result, "describe")
    assert "or maybe pop" in text


def test_render_low_scores_says_not_sure():
    result = _result(genre_top=("rock", 0.10), mood_top=("happy", 0.10),
                     instruments_top=(("guitar", 0.10),))
    result["instruments"] = [("guitar", 0.10, 0.4)]
    text = listenmod.render_result(result, "describe")
    assert "not sure" in text.lower()


def test_render_instrument_yes_maybe_no():
    result = _result()
    result["asked"] = ("piano", 0.50, 0.6, 1)
    assert listenmod.render_result(
        result, "instrument", "piano").startswith("Yes")
    result["asked"] = ("piano", 0.30, 0.3, 2)
    assert "Maybe" in listenmod.render_result(
        result, "instrument", "piano")
    result["asked"] = ("saxophone", 0.15, 0.1, 7)
    assert listenmod.render_result(
        result, "instrument", "saxophone").startswith("I don't hear")


def test_render_name_adds_cant_name_line():
    text = listenmod.render_result(_result(), "name")
    assert "can't name songs" in text
    assert "rock" in text


# --- listen_once: gates, silence, refusals ---

def test_listen_refuses_when_model_missing(tmp_path):
    ok, result, reason = listenmod.listen_once(
        switches=dict(SWITCHES_ON), base=tmp_path,
        _audio=_sine())
    assert ok is False and result is None
    assert "missing" in reason
    assert "larger_clap_music" in reason


def test_listen_refuses_master_off(tmp_path):
    ok, _r, reason = listenmod.listen_once(
        switches={"master": False},
        base=tmp_path, _audio=_sine())
    assert ok is False
    assert "master" in reason.lower()


def test_listen_silence_is_not_a_failure(tmp_path):
    _fake_model_dir(tmp_path)
    ok, result, reason = listenmod.listen_once(
        switches=dict(SWITCHES_ON), base=tmp_path,
        _audio=[0.0] * 4800)
    assert ok is False and result is None
    assert reason == ""


def test_listen_refuses_without_onnxruntime(tmp_path, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "onnxruntime", None)
    ok, _r, reason = listenmod.listen_once(
        switches=dict(SWITCHES_ON), base=tmp_path,
        _audio=_sine())
    assert ok is False
    assert "onnxruntime" in reason


def test_model_status_names_each_missing_file(tmp_path):
    mdir = tmp_path / "models" / "larger_clap_music"
    (mdir / "onnx").mkdir(parents=True)
    (mdir / "onnx" / "audio_model.onnx").write_bytes(b"fake")
    status = listenmod.model_status(base=tmp_path)
    assert "text_model.onnx" in status
    assert "audio_model.onnx" not in status


# --- handle_chat_turn ---

def test_handle_chat_turn_answers_with_hedge(tmp_path):
    _fake_model_dir(tmp_path)
    cos = _cosines(genre={0: 0.45}, mood={0: 0.40},
                   instruments={1: 0.50, 0: 0.35})
    reply = listenmod.handle_chat_turn(
        "what's this song like?", switches=dict(SWITCHES_ON),
        base=tmp_path, _audio=_sine(), _sessions=_sessions(cos),
        _tokenizer=FakeTokenizer())
    assert reply is not None
    assert "rock" in reply
    assert "guitar" in reply


def test_handle_chat_turn_instrument_question(tmp_path):
    _fake_model_dir(tmp_path)
    cos = _cosines(instruments={0: 0.50, 1: 0.35}, extra=[0.50])
    reply = listenmod.handle_chat_turn(
        "is there piano in this?", switches=dict(SWITCHES_ON),
        base=tmp_path, _audio=_sine(), _sessions=_sessions(cos),
        _tokenizer=FakeTokenizer())
    assert reply is not None
    assert reply.startswith("Yes")


def test_handle_chat_turn_silence_says_so(tmp_path):
    _fake_model_dir(tmp_path)
    reply = listenmod.handle_chat_turn(
        "what kind of music is this?", switches=dict(SWITCHES_ON),
        base=tmp_path, _audio=[0.0] * 4800)
    assert reply is not None
    assert "Nothing is playing" in reply


def test_handle_chat_turn_returns_none_for_other_turns():
    assert listenmod.handle_chat_turn(
        "make a tune", switches=dict(SWITCHES_ON)) is None
    assert listenmod.handle_chat_turn(
        "hello", switches=dict(SWITCHES_ON)) is None


def test_handle_chat_turn_never_raises(tmp_path):
    assert listenmod.handle_chat_turn(
        None, switches=dict(SWITCHES_ON)) is None
    # A listening question with a non-dict switches value
    # falls back to the live switches file and answers with
    # a plain refusal on this Linux box (no Windows tap) —
    # a string, never a crash, never silence.
    _fake_model_dir(tmp_path)
    reply = listenmod.handle_chat_turn(
        "what's this song like?", switches="not a dict",
        base=tmp_path)
    assert isinstance(reply, str) and reply
