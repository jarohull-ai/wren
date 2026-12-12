"""Tests for tools/sound_listen.py — general sound identification
(CLAP, laion/clap-htsat-unfused, INT8/FP32 ONNX).

Mocked throughout: fake ONNX sessions (fixed embeddings),
fake tokenizer, fake audio windows. No real model, no real
audio, no downloads, no network, no microphone. Never touches
the live models/ folder — every test uses tmp_path as base.
The real-model proof (real INT8 model on synthesized sounds)
lives in /tmp/proof_clap.py, not here. Its measured results
(Nov 17-18, this sandbox, real Xenova/clap-htsat-unfused INT8):
sessions load 54 s; first score 66 s (warmup), then ~5 s per
10 s window. Synthesized sounds: siren outside-top 0.247 with
asked "siren" 0.414 rank 1; rain outside-top 0.242 with asked
"rain" 0.266 rank 1; phone asked "phone ringing" 0.250 rank 1
(fixed-label top was "alarm" 0.221); doorbell asked 0.146 rank
8 (pure-sine chime is a poor doorbell); birds asked 0.081 rank
12 (sine chirps are poor birds). Silence scores ~0.19-0.21
across labels and renders "not sure". Synthetic tones are weak
stand-ins — the pipeline is proven, accuracy on real sounds is
still the device gate, and the 0.35/0.25 hedges stay starting
guesses until real-clip measurements exist.

Model fingerprints (the files downloaded into models/):
- models/clap_general/onnx/audio_model_quantized.onnx:
  34,301,667 bytes,
  sha256 3fcff2c8824e7bcb83a983f2a49edab3b60cbcf4872ac70efee517355173bd1f
- models/clap_general/onnx/text_model_quantized.onnx:
  126,603,263 bytes,
  sha256 1a3df8b197e249816e08415fd040434c44762b2eea7eb7bf8a48a0f0bf3c14e5
- models/clap_general/vocab.json: 798,293 bytes,
  sha256 ed19656ea1707df69134c4af35c8ceda2cc9860bf2c3495026153a133670ab5e
- models/clap_general/merges.txt: 456,318 bytes,
  sha256 1ce1664773c50f3e0cc8842619a93edc4624525b728b188a9e0be33b7726adc5
- models/nemo_en_titanet_small.onnx: 40,257,283 bytes,
  sha256 ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a03
  9063ca22f515a789e (matches install.py's recorded fingerprint)
"""

import math
import struct
from pathlib import Path

import numpy as np
import pytest

from tools import sound_listen as slmod

SWITCHES_ON = {"master": True}
N_ROOM = len(slmod.ROOM_SOUNDS)
N_OUTSIDE = len(slmod.OUTSIDE_SOUNDS)


def _sine(seconds=0.5, freq=440.0, rate=48000, amp=0.5):
    return [amp * math.sin(2 * math.pi * freq * i / rate)
            for i in range(int(seconds * rate))]


class FakeAudioSession:
    """Audio encoder fake: the audio embedding is the first
    basis vector, so a label's cosine is exactly the first
    component of its text embedding."""

    def run(self, outputs, inputs):
        assert outputs == ["audio_embeds"]
        assert list(inputs) == ["input_features"]
        assert inputs["input_features"].shape == (
            1, 1, slmod.FRAMES_PER_WINDOW, slmod.N_MELS)
        return [np.array([[1.0] + [0.0] * 511], dtype=np.float32)]


class FakeTextSession:
    """Text encoder fake: ``cosines`` is one cosine per label
    row, in the order score_audio embeds them (room, outside,
    then extras). Row i is a unit vector whose first component
    is cosines[i].

    The Xenova text model takes input_ids ONLY — no
    attention_mask input, unlike the music CLAP conversion —
    so this fake asserts exactly that."""

    def __init__(self, cosines):
        self.cosines = list(cosines)

    def run(self, outputs, inputs):
        assert outputs == ["text_embeds"]
        assert list(inputs) == ["input_ids"], (
            "text run must pass input_ids only, got %s"
            % sorted(inputs))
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


def _cosines(room=None, outside=None, extra=()):
    """Cosine list in score_audio order: room labels, outside
    labels, then extras. Each arg is a dict of index -> cosine
    (indexes into the fixed label lists)."""
    out = [0.10] * N_ROOM + [0.15] * N_OUTSIDE
    for idx, cos in (room or {}).items():
        out[idx] = cos
    for idx, cos in (outside or {}).items():
        out[N_ROOM + idx] = cos
    out.extend(extra)
    return out


def _fake_model_dir(tmp_path, pair="int8"):
    """Listener model files present (empty bytes) — enough for
    model_status() to pass, so a listen can proceed to
    capture/scoring with injected fakes."""
    mdir = tmp_path / "models" / "clap_general"
    if pair == "int8":
        files = (slmod.AUDIO_MODEL_INT8, slmod.TEXT_MODEL_INT8)
    else:
        files = (slmod.AUDIO_MODEL_FP32, slmod.TEXT_MODEL_FP32)
    for rel in files + slmod.TOKENIZER_FILES:
        path = mdir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake")
    return mdir


# --- Request parsing ---

def test_parse_sound_request_matches():
    assert slmod.parse_sound_request(
        "what's that sound?") == ("describe", None, "mic")
    assert slmod.parse_sound_request(
        "What is that noise?") == ("describe", None, "mic")
    assert slmod.parse_sound_request(
        "what do you hear?") == ("describe", None, "mic")
    assert slmod.parse_sound_request(
        "what's that sound outside?") == ("describe", None, "mic")
    assert slmod.parse_sound_request(
        "is that a dog barking?") == ("asked", "dog barking", "mic")
    assert slmod.parse_sound_request(
        "do you hear a siren?") == ("asked", "siren", "mic")
    assert slmod.parse_sound_request(
        "what sound is the PC making?") == (
        "describe", None, "tap")
    assert slmod.parse_sound_request(
        "is that thunder?") == ("asked", "thunder", "mic")


def test_parse_sound_request_misses_music_and_chat():
    # Music questions never match — those are the music
    # listener's, and the coordinator asks it first.
    assert slmod.parse_sound_request(
        "what's this song like?") is None
    assert slmod.parse_sound_request("what's playing?") is None
    assert slmod.parse_sound_request(
        "what kind of music is this?") is None
    assert slmod.parse_sound_request("is there piano in this?") is None
    assert slmod.parse_sound_request("make a tune") is None
    assert slmod.parse_sound_request("play some music") is None
    # "is that a good idea?" is not a sound question.
    assert slmod.parse_sound_request("is that a good idea?") is None
    assert slmod.parse_sound_request("do you hear me?") is None
    assert slmod.parse_sound_request("hello, how are you?") is None
    assert slmod.parse_sound_request("") is None
    # A weather question is not a sound question (mis-routing
    # fix, Nov 20, round 4): rain as weather belongs to the
    # research door — a room microphone cannot hear future
    # rain, nor rain outside through a wall.
    assert slmod.parse_sound_request("is it raining outside") is None
    assert slmod.parse_sound_request("is it raining?") is None
    assert slmod.parse_sound_request(
        "is it going to rain this weekend") is None
    assert slmod.parse_sound_request("is it snowing?") is None
    assert slmod.parse_sound_request(
        "is it going to snow tomorrow") is None
    # Hearing rain right now still reaches the listener.
    assert slmod.parse_sound_request("is that rain?") is not None
    assert slmod.parse_sound_request("do you hear rain?") is not None


# --- Tiering ---

def test_pick_tier_full_and_slow():
    full = slmod.pick_tier(gpu={"usable": True, "name": "RTX"},
                          avx2=True, ram_bytes=16 * 1024 ** 3)
    assert full["tier"] == "full"
    assert full["audio_file"] == slmod.AUDIO_MODEL_FP32
    slow = slmod.pick_tier(gpu={"usable": False}, avx2=False,
                           ram_bytes=8 * 1024 ** 3)
    assert slow["tier"] == "slow"
    assert slow["audio_file"] == slmod.AUDIO_MODEL_INT8
    assert "slower" in slow["note"]
    # A modern CPU without a GPU is still full tier.
    cpu = slmod.pick_tier(gpu={}, avx2=True, ram_bytes=None)
    assert cpu["tier"] == "full"


def test_model_status_falls_back_to_int8_on_full_tier(tmp_path):
    _fake_model_dir(tmp_path, pair="int8")
    full = slmod.pick_tier(gpu={"usable": True}, avx2=True,
                           ram_bytes=16 * 1024 ** 3)
    # FP32 files are absent, but the INT8 pair is there — a
    # strong PC without the big files still listens.
    assert slmod.model_status(tmp_path, full) == ""


def test_model_status_missing_names_files(tmp_path):
    slow = {"tier": "slow", "audio_file": slmod.AUDIO_MODEL_INT8,
            "text_file": slmod.TEXT_MODEL_INT8}
    reason = slmod.model_status(tmp_path, slow)
    assert "clap_general" in reason
    assert slmod.AUDIO_MODEL_INT8 in reason
    assert "silently" in reason


def test_tier_status_words():
    assert "full tier" in slmod.tier_status(
        gpu={"usable": True}, avx2=True, ram_bytes=16 * 1024 ** 3)
    assert "slow tier" in slmod.tier_status(
        gpu={}, avx2=False, ram_bytes=8 * 1024 ** 3)


# --- Features ---

def test_log_mel_features_shape_and_range():
    frames = slmod.log_mel_features(_sine(seconds=0.5))
    # 0.5 s at 48 kHz, 480 hop: (24000 + 1024 - 1024) / 480 + 1.
    assert len(frames) == 51
    assert all(len(f) == slmod.N_MELS for f in frames)
    assert all(isinstance(v, float) for f in frames for v in f)
    assert slmod.log_mel_features([]) == []
    # The general CLAP's mel range is 50-14000 Hz, not the
    # music listener's 0-24000 Hz — the filterbanks differ.
    from tools import music_listen as mlmod
    assert slmod._get_mel_filters() != mlmod._get_mel_filters()


def test_resample_samples_identity_and_upsample():
    src = [0.0, 1.0, 0.0, -1.0]
    assert slmod._resample_samples(src, 16000, 16000) == src
    up = slmod._resample_samples(src, 16000, 48000)
    assert len(up) == 12
    assert up[0] == pytest.approx(0.0)
    assert slmod._resample_samples([], 16000) == []


# --- Scoring (fake sessions) ---

def test_score_audio_ranks_room_and_outside():
    res = slmod.score_audio(
        _sine(seconds=0.5), sessions=_sessions(_cosines(
            room={0: 0.55}, outside={1: 0.42})),
        tokenizer=FakeTokenizer())
    assert res["room"][0][0] == "doorbell"
    assert res["room"][0][1] == pytest.approx(0.55)
    assert res["outside"][0][0] == "siren"
    assert res["outside"][0][1] == pytest.approx(0.42)
    assert res["frames"] == 51
    assert res["asked"] is None


def test_score_audio_asked_ranks_across_both_kinds():
    # Asked "dog barking" at 0.30, a room label at 0.50 and an
    # outside label at 0.40: the rank is 3 across both kinds,
    # not 2 inside one kind.
    res = slmod.score_audio(
        _sine(seconds=0.5), sessions=_sessions(_cosines(
            room={1: 0.50}, outside={0: 0.40}, extra=(0.30,))),
        tokenizer=FakeTokenizer(),
        extra_labels=[("room", "dog barking", "a dog barking")])
    key, cos, _prob, rank = res["asked"]
    assert key == "dog barking"
    assert cos == pytest.approx(0.30)
    assert rank == 3


def test_score_audio_empty_raises_plain():
    with pytest.raises(RuntimeError, match="no audio"):
        slmod.score_audio([], sessions=_sessions(_cosines()),
                          tokenizer=FakeTokenizer())


# --- Rendering ---

def test_render_describe_hedges():
    sure = {"room": [("doorbell", 0.55, 0.9)],
            "outside": [("rain", 0.20, 0.4)],
            "asked": None, "frames": 1000, "silent": False,
            "mic_note": ""}
    assert slmod.render_result(sure) == (
        "Sounds like doorbell in the room.")
    maybe = {"room": [("doorbell", 0.28, 0.5)],
             "outside": [("siren", 0.30, 0.5)],
             "asked": None, "frames": 1000, "silent": False,
             "mic_note": ""}
    text = slmod.render_result(maybe)
    assert "a bit like doorbell in the room" in text
    assert "a bit like siren outside" in text
    unsure = {"room": [("doorbell", 0.10, 0.2)],
              "outside": [("rain", 0.12, 0.2)],
              "asked": None, "frames": 1000, "silent": False,
              "mic_note": ""}
    assert "not sure what that sound is" in slmod.render_result(unsure)


def test_render_asked_yes_maybe_no():
    yes = {"room": [("dog barking", 0.50, 0.5)],
           "outside": [("rain", 0.10, 0.2)],
           "asked": ("dog barking", 0.50, 0.5, 1),
           "frames": 1000, "silent": False, "mic_note": ""}
    assert slmod.render_result(yes, "asked").startswith(
        "Yes — that sounds like dog barking.")
    no = {"room": [("doorbell", 0.50, 0.5)],
          "outside": [("rain", 0.10, 0.2)],
          "asked": ("siren", 0.12, 0.1, 30),
          "frames": 1000, "silent": False, "mic_note": ""}
    assert slmod.render_result(no, "asked").startswith(
        "I don't hear siren in this.")


# --- listen_once / chat wiring (injected audio + fakes) ---

def _listen_kwargs(tmp_path, cosines):
    return dict(switches=dict(SWITCHES_ON), base=tmp_path,
                _sessions=_sessions(cosines),
                _tokenizer=FakeTokenizer(),
                _audio=_sine(seconds=0.5))


def test_listen_once_scores_injected_audio(tmp_path):
    _fake_model_dir(tmp_path)
    ok, res, reason = slmod.listen_once(
        **_listen_kwargs(tmp_path, _cosines(room={0: 0.55})))
    assert ok and reason == ""
    assert res["room"][0][0] == "doorbell"


def test_listen_once_silence_is_not_an_error(tmp_path):
    _fake_model_dir(tmp_path)
    ok, res, reason = slmod.listen_once(
        switches=dict(SWITCHES_ON), base=tmp_path,
        _sessions=_sessions(_cosines()),
        _tokenizer=FakeTokenizer(),
        _audio=[0.0] * 48000)
    assert (ok, res, reason) == (False, None, "")


def test_listen_once_missing_model(tmp_path):
    _fake_model_dir(tmp_path)
    ok, _res, reason = slmod.listen_once(
        switches=dict(SWITCHES_ON), base=tmp_path,
        _audio=_sine(seconds=0.5))
    assert not ok and "clap_general" in reason


def test_listen_once_tap_is_windows_only(tmp_path):
    _fake_model_dir(tmp_path)
    ok, _res, reason = slmod.listen_once(
        switches=dict(SWITCHES_ON), base=tmp_path, source="tap",
        _audio=None)
    if ok:
        pytest.skip("tap unexpectedly available on this platform")
    assert "Windows only" in reason


def test_handle_chat_turn_answers_and_ignores(tmp_path):
    _fake_model_dir(tmp_path)
    reply = slmod.handle_chat_turn(
        "what's that sound?",
        **_listen_kwargs(tmp_path, _cosines(room={0: 0.55})))
    assert reply == "Sounds like doorbell in the room."
    reply = slmod.handle_chat_turn(
        "is that a dog barking?",
        **_listen_kwargs(tmp_path, _cosines(
            room={2: 0.55}, extra=(0.55,))))
    assert reply is not None and reply.startswith(
        "Yes — that sounds like dog barking.")
    assert slmod.handle_chat_turn(
        "what's this song like?",
        **_listen_kwargs(tmp_path, _cosines())) is None
    assert slmod.handle_chat_turn(
        "is that a good idea?",
        **_listen_kwargs(tmp_path, _cosines())) is None


def test_listener_status_names_each_blocker(tmp_path):
    assert "clap_general" in slmod.listener_status(
        dict(SWITCHES_ON), tmp_path)
    _fake_model_dir(tmp_path)
    assert slmod.listener_status(dict(SWITCHES_ON), tmp_path) == ""
    assert "Windows only" in slmod.listener_status(
        dict(SWITCHES_ON), tmp_path, source="tap")
