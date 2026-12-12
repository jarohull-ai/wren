"""Video maker — Wren makes a video for whatever the owner
asks it to make a video for (Bunny, Nov 13 ~05:24 CST,
generalized Nov 13 ~05:27 CST: not explainers only). The
module picks the shape of the video from the ask:

- explainer: a plain-words script, spoken aloud, a picture
  or chart per scene with a slow pan/zoom, a quiet tune
  underneath, and simple synthesized sounds at the scene
  changes.
- music video: a tune, with pictures moving along with the
  music — the tune is the point, so no tune means no video.
- slideshow: pictures, one after another, with a tune if
  one can be made — a slideshow with no pictures is nothing,
  so that refuses plainly.

An ask that does not say which kind ("make a video of
rainbows") does not get guessed at: Wren asks which kind,
and remembers the ask until she answers.

What already existed, and what is new here:
- Pictures: tools/image_gen.py (SD 1.5, offline, downloaded
  model). Charts: tools/charts.py. Tunes: tools/music_gen.py
  (MusicGen-small, short instrumental tunes, offline).
  Voice: tools/voice.py (Piper / pyttsx3 / Windows SAPI).
- NEW here: the assembly. Nothing here invents a "video
  model" — the motion is a slow zoom over a still picture
  (Ken Burns style), the sound effects are simple synthesized
  tones, and the music is a MusicGen tune. All of that is said
  plainly in the docs and in the result.

Rules this module keeps:
- Offline-first: everything runs on this PC. The only install
  is ffmpeg itself, a free program, one-time, ASK-FIRST like
  the Playwright/Chromium step — never bundled, never silent.
  No ffmpeg on the machine means a plain refusal, never a
  fake video.
- No new switch: video making is invoked by the owner (chat
  or CLI), never proactive. Master OFF
  still refuses, like the music and picture slots.
- The finished video is a local file in videos/. Sharing or
  posting it stays needs-you — never sent, shared or uploaded
  without her explicit say-so for that video.
- No hollow features: narration is required for every scene.
  If a scene cannot be read aloud, the whole video refuses
  instead of shipping a silent clip. A scene with no picture
  gets a plain title card (labelled as such in the result),
  never a black frame pretending to be a picture.
- Sound effects are synthesized only (a "ding", a "whoosh"),
  labelled as such. MusicGen makes music, not door creaks —
  never claimed otherwise.
- Rendering is slow on weak hardware (minutes per short
  video on the T430) and runs in the calling thread; the GUI
  calls it from its chat worker thread, so the window never
  blocks. explain_background() is the thread wrapper for
  long-running callers.

Public shape (never raises — a failure is a dict with ok
False and a plain-words error):
  make_video(kind, topic, ...) -> {"ok", "path"/None,
      "scenes", "seconds", "detail", "warnings", "error"}
  explain(topic, ...) — make_video("explainer", ...) kept
  for the explainers name.
  make_video_background(kind, topic, ...) -> {"started",
      "job_dir", "status_file", ...} (the result lands in
      status.json)
  job_status(job_dir) / jobs_status(base=None) /
  list_videos(base=None) / running_job(base=None)
  handle_chat_turn(text, ..., background=False) -> reply
  string or None — background=True starts the render and
  returns at once; each render stage lands in status.json
  as "stage", so the GUI progress display (and `video
  status`) can show where the render is.
"""

import json
import math
import re
import shutil
import struct
import subprocess
import threading
import wave
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

VIDEOS_DIRNAME = "videos"
WIDTH = 1280
HEIGHT = 720
FPS = 30
MAX_SCENES = 8
MAX_SCRIPT_CHARS = 4000
MUSIC_VOLUME = 0.25
SFX_VOLUME = 0.35
SAMPLE_RATE = 44100
MIN_SCENE_SECONDS = 2.0
MUSIC_MAX_SECONDS = 30  # MusicGen's own cap: one pass, 30 s max.
RENDER_TIMEOUT_SECONDS = 1800
SOUND_KINDS = ("ding", "whoosh")

SCRIPT_PROMPT = (
    "Explain this topic in plain words, for a short video. "
    "Write {scenes} short scenes, one per paragraph, separated "
    "by a blank line. Each scene is 1 to 3 short spoken "
    "sentences — words someone could say out loud. If a scene "
    "is about numbers, write it as 'Chart: <title> — label: "
    "value, label: value'. If you are not sure about something, "
    "say so in the scene itself ('I think...', 'probably...') — "
    "never state a guess as a fact. Keep it simple enough for "
    "someone who is not a scientist. The topic is: {topic}")


def _root(base=None):
    return Path(base) if base else BASE


def _videos_dir(base=None):
    return _root(base) / VIDEOS_DIRNAME


def _read_switches(base=None):
    try:
        data = json.loads((_root(base) / "self" / "switches.json")
                          .read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _gate(base=None):
    """Master OFF refuse, like the music and
    picture slots. Returns a plain error string, or None."""
    s = _read_switches(base)
    if s.get("master") is False:
        return "Master switch is OFF — video making is off. Turn the Master switch on in the Switches tab."
    return None


def _progress(progress, line):
    try:
        if progress is not None:
            progress(line)
    except Exception:
        pass


# -- Request parsing ------------------------------------------------

KINDS = ("explainer", "music", "slideshow")
KIND_NAMES = {
    "explainer": "an explainer video",
    "music": "a music video",
    "slideshow": "a picture slideshow",
}

# (kind, pattern) — first match wins. "unclear" is a video
# ask with no kind in it: the caller asks which kind instead
# of guessing.
_VIDEO_PATTERNS = (
    ("explainer",
     r"make\s+(?:an?\s+)?(?:explainer\s+)?video\s+"
     r"(?:explaining|that\s+explains)\s+(.+)"),
    ("explainer",
     r"(?:explainer\s+)?video\s+explaining\s+(.+)"),
    ("music",
     r"make\s+(?:an?\s+)?music\s+video\s+(?:for|about|of|with)?\s*(.*)"),
    ("music",
     r"music\s+video\s+(?:for|about|of|with)?\s*(.*)"),
    ("slideshow",
     r"make\s+(?:an?\s+)?(?:picture\s+)?slideshow\s+"
     r"(?:of|about|with)?\s*(.*)"),
    ("slideshow",
     r"(?:picture\s+)?slideshow\s+(?:of|about|with)?\s*(.*)"),
    ("unclear",
     r"make\s+(?:an?\s+)?video\s+(?:of|about|on)\s+(.+)"),
    ("unclear",
     r"make\s+(?:an?\s+)?video\s+(.+)"),
)


def parse_video_request(text):
    """A video ask as {"kind", "topic"} — kind is one of
    "explainer" / "music" / "slideshow", or "unclear" when
    the ask does not say which kind, or "ask_topic" when
    there is no topic at all. None when the turn is not a
    video ask. Never raises."""
    try:
        from tools import phrase_match as _pm
        lowered = _pm.strip_politeness(text or "")
        if not lowered:
            return None
        # Forgiving (Nov 14): politeness around the ask is
        # stripped first, so "can you make a video explaining
        # X please" lands. The patterns stay start-anchored on
        # the stripped text on purpose — "I watched a video
        # explaining X" is chat about a video, not an ask.
        if re.match(r"make\s+(?:an?\s+)?video\s*$", lowered):
            return {"kind": "ask_topic", "topic": ""}
        for kind, pat in _VIDEO_PATTERNS:
            m = re.match(pat, lowered)
            if m:
                topic = (m.group(1) or "").strip(" .!?\t")
                if kind == "music" and not topic:
                    return {"kind": "ask_topic", "topic": ""}
                if kind == "slideshow" and not topic:
                    return {"kind": "ask_topic", "topic": ""}
                return {"kind": kind, "topic": topic}
        return None
    except Exception:
        return None


def _match_kind_word(text):
    """A bare kind answer ("explainer", "a music video", "a
    slideshow") — for answering the which-kind question.
    None when the turn is not a kind answer. Never raises."""
    try:
        lowered = (text or "").strip().lower()
        if "slideshow" in lowered or "slide show" in lowered \
                or "pictures" in lowered or "photos" in lowered:
            return "slideshow"
        if "music" in lowered:
            return "music"
        if "explain" in lowered:
            return "explainer"
        return None
    except Exception:
        return None


# -- The pending which-kind ask -------------------------------------

PENDING_FILE = "video_pending.json"


def _pending_path(base=None):
    return _root(base) / "self" / PENDING_FILE


def save_pending(topic, base=None):
    """Remember a video ask that is waiting for its kind.
    Never raises."""
    try:
        path = _pending_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        from tools import safe_io
        safe_io.atomic_write_json(
            path, {"topic": (topic or "").strip()})
    except Exception:
        pass


def load_pending(base=None):
    """The pending ask {"topic"} or None. Never raises."""
    try:
        data = json.loads(_pending_path(base).read_text(
            encoding="utf-8"))
        if isinstance(data, dict) and (data.get("topic") or ""):
            return {"topic": data["topic"]}
    except Exception:
        pass
    return None


def clear_pending(base=None):
    """Forget the pending ask. Never raises."""
    try:
        _pending_path(base).unlink(missing_ok=True)
    except Exception:
        pass


def slugify(topic):
    """A safe filename stem from a topic. Never raises."""
    try:
        stem = re.sub(r"[^a-z0-9]+", "-",
                      (topic or "").strip().lower())
        stem = stem.strip("-") or "video"
        return stem[:40]
    except Exception:
        return "video"


# -- Script ---------------------------------------------------------

def _split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    return [p for p in parts if p]


def split_script(script_text):
    """A script into scenes: one paragraph is one scene; a
    paragraph longer than 3 sentences splits into 3-sentence
    chunks. Each scene is {"text", "visual"} — "visual" is
    the scene's first sentence, the picture prompt. Empty
    scenes are dropped; at most MAX_SCENES scenes. Never
    raises."""
    try:
        raw = (script_text or "").strip()
        if not raw:
            return []
        scenes = []
        for para in re.split(r"\n\s*\n", raw):
            para = " ".join(para.split())
            if not para:
                continue
            sentences = _split_sentences(para)
            if not sentences:
                continue
            for i in range(0, len(sentences), 3):
                chunk = sentences[i:i + 3]
                text = " ".join(chunk).strip()
                if text:
                    scenes.append({"text": text,
                                   "visual": chunk[0]})
                if len(scenes) >= MAX_SCENES:
                    return scenes
        return scenes
    except Exception:
        return []


def write_script_prompt(topic, scenes=4):
    """The prompt the brain gets for a video script. Plain
    words, scenes split by blank lines, guesses labelled."""
    return SCRIPT_PROMPT.format(scenes=max(1, min(8, int(scenes or 4))),
                                topic=(topic or "").strip())


def _default_generate_fn(prompt):
    """The brain writes the script: brain.generate, text out.
    Raises on failure — generate_script turns it into a plain
    refusal."""
    from tools import brain
    out = brain.generate("chat", prompt, max_tokens=600)
    if not isinstance(out, dict) or not out.get("ok"):
        err = out.get("error") if isinstance(out, dict) else None
        raise RuntimeError(err or "no brain loaded")
    text = (out.get("text") or "").strip()
    if not text:
        raise RuntimeError("the brain wrote nothing")
    return text


def generate_script(topic, generate_fn=None):
    """Write the script for a topic. Returns {"ok", "script"/
    None, "error"}. A missing brain is a plain refusal, never
    an invented script."""
    topic = (topic or "").strip()
    if not topic:
        return {"ok": False, "script": None,
                "error": "I need a topic to explain — say what the "
                         "video is about."}
    fn = generate_fn or _default_generate_fn
    try:
        text = fn(write_script_prompt(topic))
        if isinstance(text, dict):
            text = text.get("text") or ""
        text = (text or "").strip()[:MAX_SCRIPT_CHARS]
    except Exception as exc:
        return {"ok": False, "script": None,
                "error": ("I could not write the script for %r — %s. "
                          "No video was made." % (
                              topic, _plain_error(exc)))}
    if not text:
        return {"ok": False, "script": None,
                "error": ("The script came back empty for %r — no "
                          "video was made." % topic)}
    return {"ok": True, "script": text, "error": ""}


def _plain_error(exc):
    msg = str(exc) or exc.__class__.__name__
    if "no brain loaded" in msg.lower():
        return ("no brain is loaded — I cannot write the script "
                "until a brain model is there")
    return msg


# -- Narration ------------------------------------------------------

def narration_available():
    """(ok, engine-or-reason): is there a speech engine on
    this machine at all? Never raises."""
    try:
        from tools import voice as voicemod
        name = voicemod.tts_engine_name()
        if name == "none":
            return False, voicemod.tts_status()
        return True, name
    except Exception as exc:
        return False, ("I could not check for a speech engine "
                       "(%s)." % exc.__class__.__name__)


def _write_wav_pcm(path, pcm_bytes, sample_rate):
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(bytes(pcm_bytes))
    return out


def _wav_seconds(path):
    try:
        with wave.open(str(path), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate() or 1)
    except Exception:
        return 0.0


def _tts_narrator(text, out_path):
    """The production narrator: Piper first (PCM bytes to a
    WAV), then pyttsx3 save-to-file. Returns {"ok", "path",
    "seconds", "error"}. Never claims a voice that is not
    there."""
    text = (text or "").strip()
    if not text:
        return {"ok": False, "path": None, "seconds": None,
                "error": "nothing to read aloud — the scene was empty."}
    try:
        from tools import voice as voicemod
    except Exception as exc:
        return {"ok": False, "path": None, "seconds": None,
                "error": ("I could not reach the voice code (%s) — no "
                          "narration was made." % exc.__class__.__name__)}
    # Piper, when a voice model is actually present.
    try:
        if voicemod._piper_available():
            voice = voicemod._load_piper_voice(
                voicemod.piper_voice_path())
            pcm = bytearray()
            rate = None
            for sentence in voicemod.split_sentences(text):
                for chunk in voice.synthesize(sentence):
                    pcm += chunk.audio_int16_bytes
                    rate = chunk.sample_rate
            if pcm and rate:
                out = _write_wav_pcm(out_path, bytes(pcm), rate)
                return {"ok": True, "path": str(out),
                        "seconds": _wav_seconds(out), "error": ""}
    except Exception:
        pass  # fall through to pyttsx3; a Piper failure is not
        # a verdict on the other engine.
    try:
        import pyttsx3
    except Exception:
        pyttsx3 = None
    if pyttsx3 is not None:
        try:
            engine = pyttsx3.init()
            engine.save_to_file(text, str(out_path))
            engine.runAndWait()
            out = Path(out_path)
            if out.is_file() and out.stat().st_size > 0:
                return {"ok": True, "path": str(out),
                        "seconds": _wav_seconds(out), "error": ""}
        except Exception:
            pass
    return {"ok": False, "path": None, "seconds": None,
            "error": voicemod.tts_status() or
            "No speech engine on this machine — install pyttsx3 "
            "or put a Piper voice model in voices/ before I can "
            "read scenes aloud."}


def synthesize_narration(text, out_path, narrator=None):
    """Read one scene aloud to a WAV file. ``narrator`` is a
    test hook: narrator(text, path) -> {"ok", "path",
    "seconds", "error"}. Production passes None and gets the
    real TTS path. Never raises."""
    fn = narrator or _tts_narrator
    try:
        res = fn((text or "").strip(), str(out_path))
    except Exception as exc:
        return {"ok": False, "path": None, "seconds": None,
                "error": ("Narration failed (%s) — no voice was "
                          "made for this scene."
                          % exc.__class__.__name__)}
    if not isinstance(res, dict) or not res.get("ok"):
        err = res.get("error") if isinstance(res, dict) else None
        return {"ok": False, "path": None, "seconds": None,
                "error": err or "Narration failed — no voice was "
                "made for this scene."}
    return {"ok": True, "path": res.get("path") or str(out_path),
            "seconds": res.get("seconds") or 0.0, "error": ""}


# -- Visuals --------------------------------------------------------

def choose_visual(scene_text):
    """What picture a scene gets: ("chart", data) when the
    scene is written as chart data, else ("picture", prompt).
    A chart scene starts with "Chart:" and carries "label:
    value" pairs. Never raises."""
    try:
        text = (scene_text or "").strip()
        m = re.match(r"(?i)chart\s*:\s*(.+)", text, re.DOTALL)
        if not m:
            return "picture", (text.split(".")[0] or text).strip()
        rest = m.group(1).strip()
        title, _, body = rest.partition("—")
        title = title.strip() or "Chart"
        data = _parse_chart_pairs(body.strip() or title)
        if data is None:
            return "picture", (text.split(".")[0] or text).strip()
        data = dict(data)
        data["title"] = title
        return "chart", data
    except Exception:
        return "picture", (scene_text or "").strip()


def _parse_chart_pairs(body):
    """'label: value, label: value' into charts.parse shape,
    or None when it is not chart data. Never raises."""
    try:
        from tools import charts
        parsed = charts.parse(body)
        if not parsed.get("error") and parsed.get("points"):
            return parsed
        points = []
        for part in (body or "").split(","):
            part = part.strip()
            if ":" not in part:
                return None
            label, num = part.split(":", 1)
            try:
                points.append((label.strip(), float(num.strip())))
            except ValueError:
                return None
        if not points:
            return None
        return {"points": points, "title": "Chart", "error": None}
    except Exception:
        return None


def _pil():
    from PIL import Image, ImageDraw, ImageFont
    return Image, ImageDraw, ImageFont


def render_chart_png(data, path, width=WIDTH, height=HEIGHT):
    """Draw a bar chart to PNG with PIL, from
    charts.bar_geometry. Returns the path. Never invents
    numbers — the data is the data."""
    Image, ImageDraw, ImageFont = _pil()
    from tools import charts
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()
    title = (data or {}).get("title") or "Chart"
    draw.text((40, 24), str(title)[:80], fill="black", font=font)
    rects = charts.bar_geometry(data, width - 120, height - 160)
    if rects:
        top = max(r[3] for r in rects) or 1
        for (x, y, w, h, label, value) in rects:
            draw.rectangle([40 + x, 80 + y, 40 + x + w, 80 + y + h],
                           fill=(70, 130, 180))
            draw.text((40 + x, 80 + y - 14),
                      str(charts._fmt(value)), fill="black", font=font)
            draw.text((40 + x, 80 + top + 8),
                      str(label)[:14], fill="black", font=font)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out), format="PNG")
    return out


def title_card_png(text, path, width=WIDTH, height=HEIGHT):
    """A plain title card: dark background, the scene's words
    in white. This is what a scene gets when no picture could
    be made — labelled as a title card in the result, never
    dressed up as a picture. Returns the path."""
    Image, ImageDraw, ImageFont = _pil()
    img = Image.new("RGB", (width, height), (26, 42, 58))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()
    words = (text or "").strip().split()
    lines, cur = [], ""
    for word in words:
        trial = (cur + " " + word).strip()
        if len(trial) > 52 and cur:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    lines = lines[:10]
    total_h = len(lines) * 28
    y = (height - total_h) // 2
    for line in lines:
        w = draw.textlength(line, font=font)
        draw.text(((width - w) // 2, y), line, fill="white",
                  font=font)
        y += 28
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out), format="PNG")
    return out


def make_scene_visual(scene, out_path, image_runner=None):
    """One scene's picture: a chart where the scene carries
    chart data, else a picture from the image slot. When the
    picture cannot be made, a title card stands in — the
    result says so in "warning", and kind is "title", never
    "picture". Returns {"ok", "path", "kind", "warning",
    "error"}. Never raises."""
    scene = scene or {}
    text = (scene.get("text") or "").strip()
    kind, payload = choose_visual(text)
    out = Path(out_path)
    try:
        if kind == "chart":
            render_chart_png(payload, out)
            return {"ok": True, "path": str(out), "kind": "chart",
                    "warning": "", "error": ""}
    except Exception as exc:
        return {"ok": False, "path": None, "kind": kind,
                "warning": "",
                "error": ("I could not draw the chart for this scene "
                          "(%s)." % exc.__class__.__name__)}
    # Picture from the image slot (its own switch + hardware
    # checks live in the runner — an OFF switch or a missing
    # model comes back here as a plain error, and the scene
    # falls back to a title card instead of failing the video).
    try:
        if image_runner is None:
            from tools import image_gen as imagemod
            image_runner = imagemod.get_image_runner()
        prompt = payload if isinstance(payload, str) else text
        res = image_runner.generate(prompt, str(out))
    except Exception as exc:
        res = {"ok": False,
               "error": ("I could not reach the picture slot (%s)."
                         % exc.__class__.__name__)}
    if isinstance(res, dict) and res.get("ok"):
        return {"ok": True, "path": str(out), "kind": "picture",
                "warning": "", "error": ""}
    err = (res.get("error") if isinstance(res, dict) else None) \
        or "the picture slot gave no reason"
    try:
        title_card_png(text, out)
    except Exception as exc:
        return {"ok": False, "path": None, "kind": "picture",
                "warning": "",
                "error": ("I could not make a picture for this scene "
                          "(%s), and the title card failed too (%s)."
                          % (err, exc.__class__.__name__))}
    return {"ok": True, "path": str(out), "kind": "title",
            "warning": ("Scene %r has a title card instead of a "
                        "picture — %s." % (text[:60], err)),
            "error": ""}


# -- Sounds (synthesized only) --------------------------------------

def synthesize_sound(kind, out_path, duration_s=0.8,
                     sample_rate=SAMPLE_RATE):
    """One simple synthesized sound: "ding" (a soft sine
    blip) or "whoosh" (shaped noise). These are tones made
    here, not recordings — the docs say so. Returns {"ok",
    "path", "error"}. Never raises."""
    kind = (kind or "").strip().lower()
    if kind not in SOUND_KINDS:
        return {"ok": False, "path": None,
                "error": ("I only know how to synthesize %s — %r is "
                          "not a sound I can make."
                          % (" and ".join(SOUND_KINDS), kind))}
    try:
        n = max(1, int(float(duration_s) * sample_rate))
        frames = bytearray()
        if kind == "ding":
            for i in range(n):
                t = i / sample_rate
                env = math.exp(-4.0 * t / max(duration_s, 0.01))
                v = 0.5 * env * math.sin(2 * math.pi * 880.0 * t)
                frames += struct.pack("<h", int(max(-1.0, min(
                    1.0, v)) * 32767))
        else:  # whoosh: noise swelled in and out, smoothed.
            import random
            rng = random.Random(1234)
            prev = 0.0
            for i in range(n):
                t = i / n
                env = math.sin(math.pi * t) ** 2
                raw = rng.uniform(-1.0, 1.0)
                prev = 0.92 * prev + 0.08 * raw
                v = 0.4 * env * prev
                frames += struct.pack("<h", int(max(-1.0, min(
                    1.0, v)) * 32767))
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate))
            wf.writeframes(bytes(frames))
        return {"ok": True, "path": str(out), "error": ""}
    except Exception as exc:
        return {"ok": False, "path": None,
                "error": ("I could not synthesize that sound (%s)."
                          % exc.__class__.__name__)}


# -- Audio mixing (stdlib only) -------------------------------------

def _read_wav_mono(path):
    """A WAV file as (samples as floats -1..1, sample rate).
    8/16-bit mono or stereo. Raises on anything else."""
    with wave.open(str(path), "rb") as wf:
        nch = wf.getnchannels()
        width = wf.getsampwidth()
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if width == 2:
        vals = struct.unpack("<%dh" % (len(raw) // 2), raw)
        samples = [v / 32768.0 for v in vals]
    elif width == 1:
        samples = [(b - 128) / 128.0 for b in raw]
    else:
        raise ValueError("unsupported sample width %d" % width)
    if nch == 2:
        samples = [(samples[i] + samples[i + 1]) / 2.0
                   for i in range(0, len(samples) - 1, 2)]
    return samples, int(rate)


def _resample(samples, src_rate, dst_rate):
    if src_rate == dst_rate or not samples:
        return list(samples)
    ratio = float(src_rate) / float(dst_rate)
    n = max(1, int(len(samples) / ratio))
    out = []
    for i in range(n):
        pos = i * ratio
        j = int(pos)
        frac = pos - j
        a = samples[min(j, len(samples) - 1)]
        b = samples[min(j + 1, len(samples) - 1)]
        out.append(a + (b - a) * frac)
    return out


def _write_wav_floats(path, samples, sample_rate):
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = b"".join(struct.pack(
        "<h", int(max(-1.0, min(1.0, v)) * 32767))
        for v in samples)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(frames)
    return out


def mix_audio(narration_paths, music_path, sfx_events, out_path,
              sample_rate=SAMPLE_RATE, music_gain=MUSIC_VOLUME,
              music_led=False):
    """Mix the whole soundtrack: narration clips back to
    back at full volume, the tune looped underneath at
    ``music_gain`` (quiet 0.25 under a voice), and a
    synthesized whoosh at each scene change. ``sfx_events``
    is [(seconds, wav_path)]. With ``music_led`` True and no
    narration, the tune IS the soundtrack, at full volume —
    that is a music video. With no narration and no tune,
    there is nothing to mix. Returns {"ok", "path", "seconds",
    "error"}. Never raises."""
    try:
        track = []
        boundaries = []
        for p in (narration_paths or []):
            samples, rate = _read_wav_mono(p)
            samples = _resample(samples, rate, sample_rate)
            boundaries.append(len(track) / float(sample_rate))
            track.extend(samples)
        total = len(track)
        music = None
        if music_path:
            try:
                msamples, mrate = _read_wav_mono(music_path)
                music = _resample(msamples, mrate, sample_rate)
            except Exception:
                music = None  # music is garnish — a bad file
                # never kills the video, it just leaves it out.
        if total == 0:
            if music_led and music:
                mixed = list(music)
                total = len(mixed)
            else:
                return {"ok": False, "path": None, "seconds": None,
                        "error": "there is no narration and no tune "
                                 "to mix — the soundtrack would be "
                                 "silent."}
        else:
            mixed = list(track)
            if music:
                for i in range(total):
                    mixed[i] += (music_gain *
                                 music[i % len(music)])
        for when, spath in (sfx_events or []):
            try:
                ssamples, srate = _read_wav_mono(spath)
                ssamples = _resample(ssamples, srate, sample_rate)
                start = int(float(when) * sample_rate)
                for j, v in enumerate(ssamples):
                    idx = start + j
                    if 0 <= idx < total:
                        mixed[idx] += SFX_VOLUME * v
            except Exception:
                pass
        out = _write_wav_floats(out_path, mixed, sample_rate)
        return {"ok": True, "path": str(out),
                "seconds": total / float(sample_rate), "error": ""}
    except Exception as exc:
        return {"ok": False, "path": None, "seconds": None,
                "error": ("I could not mix the soundtrack (%s)."
                          % exc.__class__.__name__)}


# -- ffmpeg -----------------------------------------------------------

def ffmpeg_path(ffmpeg=None):
    """The ffmpeg program to run, or None. ``ffmpeg`` is a
    test hook (a path, or False to force 'missing')."""
    if ffmpeg is False:
        return None
    if isinstance(ffmpeg, str) and ffmpeg:
        return ffmpeg
    # The bundled copy first (V40.1, Nov 24, 2026: the pack
    # ships both ffmpeg binaries hash-pinned in bin/ — the
    # old code only looked on PATH, so a machine with the
    # bundled copy but no system ffmpeg still reported it
    # missing).
    import sys
    bundled = BASE / "bin" / ("ffmpeg.exe"
                              if sys.platform.startswith("win")
                              else "ffmpeg")
    if bundled.is_file():
        return str(bundled)
    return shutil.which("ffmpeg")


def ffmpeg_install_note():
    """Plain words for a machine without ffmpeg: what it is,
    and the one-time install, per system. Never raises."""
    import sys
    if sys.platform.startswith("win"):
        how = ("winget install Gyan.FFmpeg in a terminal, then "
               "close and reopen Wren")
    elif sys.platform == "darwin":
        how = "brew install ffmpeg in a terminal"
    else:
        how = ("sudo apt install ffmpeg in a terminal (or your "
               "distro's ffmpeg package)")
    return ("ffmpeg is the free video program that puts the "
            "pictures, voice and music together into the mp4. The "
            "Wren zip bundles a copy in bin/, but it is not in "
            "this copy — install it with: %s. Until then I can "
            "write the script and make the pictures, but I cannot "
            "put a video together." % how)


def render_video(scene_images, durations, audio_path, out_path,
                 ffmpeg=None):
    """Assemble the mp4: each still picture gets a slow zoom
    (Ken Burns style) for its scene's length, the scenes join
    in order, and the mixed soundtrack runs under it.
    ``audio_path`` may be None for a silent video (a
    slideshow with no tune). Returns {"ok", "path", "error"}.
    A missing ffmpeg is a plain refusal, never a fake video.
    Never raises."""
    images = list(scene_images or [])
    durs = [max(MIN_SCENE_SECONDS, float(d)) for d in
            (durations or [])]
    if not images or len(images) != len(durs):
        return {"ok": False, "path": None,
                "error": "I have no scenes to put together — the "
                         "video was not made."}
    exe = ffmpeg_path(ffmpeg)
    if not exe:
        return {"ok": False, "path": None,
                "error": "ffmpeg is not installed on this machine. "
                         + ffmpeg_install_note()}
    audio = Path(audio_path) if audio_path else None
    if audio is not None and not audio.is_file():
        return {"ok": False, "path": None,
                "error": "the mixed soundtrack is missing — the "
                         "video was not put together."}
    try:
        cmd = [exe, "-y"]
        # One still frame per scene (NOT -loop 1 -t): zoompan
        # outputs d frames for EACH input frame, so a looped
        # input would multiply the scene's length. A single
        # frame in, d frames out, is the honest length.
        for img in images:
            cmd += ["-i", str(img)]
        audio_idx = len(images)
        if audio is not None:
            cmd += ["-i", str(audio)]
        filters = []
        for i, dur in enumerate(durs):
            frames = max(1, int(round(dur * FPS)))
            filters.append(
                "[%d:v]scale=%d:%d:force_original_aspect_ratio=increase,"
                "crop=%d:%d,zoompan=z='min(zoom+0.0006,1.12)':d=%d:"
                "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                "s=%dx%d:fps=%d,format=yuv420p[v%d]"
                % (i, WIDTH, HEIGHT, WIDTH, HEIGHT, frames,
                   WIDTH, HEIGHT, FPS, i))
        concat = "".join("[v%d]" % i for i in range(len(images)))
        filters.append("%sconcat=n=%d:v=1:a=0[vout]"
                       % (concat, len(images)))
        cmd += ["-filter_complex", ";".join(filters),
                "-map", "[vout]"]
        if audio is not None:
            cmd += ["-map", "%d:a" % audio_idx,
                    "-c:a", "aac", "-b:a", "128k"]
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-r", str(FPS), "-shortest", str(out_path)]
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=RENDER_TIMEOUT_SECONDS)
        out = Path(out_path)
        if proc.returncode != 0 or not out.is_file():
            tail = (proc.stderr or "")[-600:].strip()
            return {"ok": False, "path": None,
                    "error": ("ffmpeg could not put the video "
                              "together (exit %d)%s — no video file "
                              "was made." % (
                                  proc.returncode,
                                  (": " + tail) if tail else ""))}
        return {"ok": True, "path": str(out), "error": ""}
    except subprocess.TimeoutExpired:
        return {"ok": False, "path": None,
                "error": ("ffmpeg took longer than %d minutes putting "
                          "the video together, so I stopped it — no "
                          "video file was made."
                          % (RENDER_TIMEOUT_SECONDS // 60))}
    except Exception as exc:
        return {"ok": False, "path": None,
                "error": ("I could not run ffmpeg (%s) — no video "
                          "file was made." % exc.__class__.__name__)}


# -- The maker ------------------------------------------------------

def _job_dir(base, slug):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = _videos_dir(base) / ("%s-%s" % (slug, stamp))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_status(job_dir, result):
    try:
        from tools import safe_io
        safe_io.atomic_write_json(
            Path(job_dir) / "status.json", dict(result))
    except Exception:
        pass


def _fail(kind, topic, job_dir, error):
    res = {"ok": False, "kind": kind, "topic": topic,
           "path": None, "scenes": 0, "seconds": None,
           "detail": "", "warnings": [], "error": error,
           "job_dir": str(job_dir) if job_dir else ""}
    if job_dir:
        _write_status(job_dir, dict(res, state="failed"))
    return res


def _stopped(kind, topic, job_dir):
    """The render was stopped between steps (the owner said
    \"stop that\" — the cancel registry set the stop event).
    No video file is made; the scenes and pictures already
    made stay in the job folder, and the status says
    \"stopped\" so `video status` reports it plainly."""
    res = {"ok": False, "kind": kind, "topic": topic,
           "path": None, "scenes": 0, "seconds": None,
           "detail": "", "warnings": [],
           "error": ("The video render was stopped — no video "
                     "file was made."),
           "job_dir": str(job_dir) if job_dir else ""}
    if job_dir:
        _write_status(job_dir, dict(res, state="stopped"))
    return res


def _is_stopped(stop_event):
    """True when a stop was asked for. Never raises."""
    try:
        return bool(stop_event is not None
                    and stop_event.is_set())
    except Exception:
        return False


def _done(kind, topic, job_dir, path, scenes, seconds, warnings):
    noun = "scenes" if kind == "explainer" else "pictures"
    detail = ("Your %s about %s is ready: %s (%d %s, %.0f "
              "seconds)." % (KIND_NAMES.get(kind, "video"), topic,
                             path, scenes, noun, seconds or 0))
    res = {"ok": True, "kind": kind, "topic": topic,
           "path": str(path), "scenes": scenes,
           "seconds": round(float(seconds or 0), 1),
           "detail": detail, "warnings": list(warnings or []),
           "error": "", "job_dir": str(job_dir)}
    _write_status(job_dir, dict(res, state="done"))
    return res


def _make_tune(prompt, out_path, duration_s, music_runner=None):
    """One tune from the music slot. The slot itself checks
    its switch, its model and the hardware — an OFF switch
    or an old PC comes back here as a plain error. Returns
    the runner's dict. Never raises."""
    try:
        if music_runner is None:
            from tools import music_gen as musicmod
            music_runner = musicmod.get_music_runner()
        return music_runner.generate(
            prompt, str(out_path),
            duration_s=max(1.0, min(float(MUSIC_MAX_SECONDS),
                                    float(duration_s or 10))))
    except Exception as exc:
        return {"ok": False, "path": None,
                "error": ("I could not reach the music slot (%s)."
                          % exc.__class__.__name__)}


def _make_pictures(prompt, count, job_dir, image_runner=None,
                   stop_event=None):
    """``count`` pictures from the image slot, one per seed
    (seeds are what make them different pictures, not the
    same one over and over). A picture that cannot be made
    becomes a title card, labelled in the warnings. Returns
    (paths, warnings, real_pictures). Never raises."""
    try:
        if image_runner is None:
            from tools import image_gen as imagemod
            image_runner = imagemod.get_image_runner()
    except Exception as exc:
        image_runner = None
        runner_error = ("I could not reach the picture slot (%s)."
                        % exc.__class__.__name__)
    else:
        runner_error = ""
    paths, warnings, real = [], [], 0
    for i in range(max(1, int(count or 1))):
        if _is_stopped(stop_event):
            break
        out = Path(job_dir) / ("picture-%d.png" % (i + 1))
        made = False
        if image_runner is not None:
            try:
                res = image_runner.generate(prompt, str(out),
                                            seed=i + 1)
                made = isinstance(res, dict) and res.get("ok")
                if not made:
                    runner_error = (res.get("error")
                                    if isinstance(res, dict) else None) \
                        or "the picture slot gave no reason"
            except Exception as exc:
                runner_error = ("the picture slot failed (%s)."
                                % exc.__class__.__name__)
        if made:
            real += 1
        else:
            try:
                title_card_png(prompt, out)
                warnings.append(
                    "Picture %d is a title card instead of a "
                    "picture — %s." % (i + 1, runner_error))
            except Exception:
                continue
        paths.append(str(out))
    return paths, warnings, real


def _make_explainer(topic, job_dir, generate_fn, image_runner,
                    music_runner, narrator, ffmpeg, base, progress,
                    script_text, stop_event=None):
    _progress(progress, "Writing the script for %s..." % topic)
    ok_engine, engine_note = narration_available()
    if not ok_engine:
        return _fail("explainer", topic, job_dir,
                     "I cannot read scenes aloud on this machine — "
                     "%s No video was made." % engine_note)
    if script_text:
        script = (script_text or "").strip()
        if not script:
            return _fail("explainer", topic, job_dir,
                         "The script was empty — no video was made.")
    else:
        made = generate_script(topic, generate_fn)
        if not made.get("ok"):
            return _fail("explainer", topic, job_dir,
                         made.get("error") or
                         "I could not write the script.")
        script = made["script"]
    scenes = split_script(script)
    if not scenes:
        return _fail("explainer", topic, job_dir,
                     "The script had no scenes in it — no video "
                     "was made.")
    try:
        (Path(job_dir) / "script.txt").write_text(
            script, encoding="utf-8")
    except Exception:
        pass
    if _is_stopped(stop_event):
        return _stopped("explainer", topic, job_dir)
    images, durations, narrations, warnings = [], [], [], []
    boundaries = []
    for i, scene in enumerate(scenes):
        if _is_stopped(stop_event):
            return _stopped("explainer", topic, job_dir)
        _progress(progress, "Reading scene %d of %d aloud..."
                  % (i + 1, len(scenes)))
        narr = synthesize_narration(
            scene["text"], Path(job_dir) / ("scene-%d.wav" % (i + 1)),
            narrator=narrator)
        if not narr.get("ok"):
            return _fail("explainer", topic, job_dir,
                         "Scene %d could not be read aloud (%s) — "
                         "a video with a silent scene would be a "
                         "broken video, so no video was made."
                         % (i + 1, narr.get("error") or "no reason"))
        narrations.append(narr["path"])
        durations.append(max(MIN_SCENE_SECONDS,
                             float(narr.get("seconds") or 0.0)))
        boundaries.append(sum(durations[:-1]))
        if _is_stopped(stop_event):
            return _stopped("explainer", topic, job_dir)
        _progress(progress, "Making the picture for scene %d of %d..."
                  % (i + 1, len(scenes)))
        vis = make_scene_visual(
            scene, Path(job_dir) / ("scene-%d.png" % (i + 1)),
            image_runner=image_runner)
        if not vis.get("ok"):
            return _fail("explainer", topic, job_dir,
                         vis.get("error") or
                         "I could not make a picture for a scene.")
        images.append(vis["path"])
        if vis.get("warning"):
            warnings.append(vis["warning"])
    total_narration = sum(durations)
    if _is_stopped(stop_event):
        return _stopped("explainer", topic, job_dir)
    _progress(progress, "Making a quiet tune to go underneath...")
    music_path = None
    tune = _make_tune(
        "gentle background music for a video explaining %s" % topic,
        Path(job_dir) / "music.wav",
        min(total_narration, MUSIC_MAX_SECONDS),
        music_runner=music_runner)
    if isinstance(tune, dict) and tune.get("ok"):
        music_path = tune.get("path")
    else:
        err = (tune.get("error") if isinstance(tune, dict)
               else None) or "the music slot gave no reason"
        warnings.append("No music in this video — %s." % err)
    sfx_events = []
    whoosh = synthesize_sound("whoosh", Path(job_dir) / "whoosh.wav")
    if whoosh.get("ok"):
        sfx_events = [(b, whoosh["path"]) for b in boundaries[1:]]
    if _is_stopped(stop_event):
        return _stopped("explainer", topic, job_dir)
    _progress(progress, "Mixing the voice, music and sounds...")
    mixed = mix_audio(narrations, music_path, sfx_events,
                      Path(job_dir) / "soundtrack.wav")
    if not mixed.get("ok"):
        return _fail("explainer", topic, job_dir,
                     mixed.get("error") or
                     "I could not mix the soundtrack.")
    if _is_stopped(stop_event):
        return _stopped("explainer", topic, job_dir)
    _progress(progress, "Putting the video together — this is the "
              "slow part on this machine, a few minutes for a "
              "short video.")
    rendered = render_video(images, durations, mixed["path"],
                            Path(job_dir) / ("%s.mp4" % slugify(topic)),
                            ffmpeg=ffmpeg)
    if not rendered.get("ok"):
        return _fail("explainer", topic, job_dir,
                     rendered.get("error") or
                     "The video could not be put together.")
    return _done("explainer", topic, job_dir, rendered["path"],
                 len(scenes), sum(durations), warnings)


def _make_music_video(topic, job_dir, image_runner, music_runner,
                      ffmpeg, base, progress, picture_count,
                      music_seconds, stop_event=None):
    _progress(progress, "Making the tune for %s..." % topic)
    tune = _make_tune(topic, Path(job_dir) / "music.wav",
                      music_seconds or MUSIC_MAX_SECONDS,
                      music_runner=music_runner)
    if not isinstance(tune, dict) or not tune.get("ok"):
        err = (tune.get("error") if isinstance(tune, dict)
               else None) or "the music slot gave no reason"
        return _fail("music", topic, job_dir,
                     "I could not make the tune for this music video "
                     "(%s) — a music video without music is just "
                     "pictures, so no video was made." % err)
    tune_seconds = _wav_seconds(tune["path"])
    if tune_seconds <= 0:
        return _fail("music", topic, job_dir,
                     "The tune came back with no sound in it — no "
                     "video was made.")
    if _is_stopped(stop_event):
        return _stopped("music", topic, job_dir)
    count = picture_count or 4
    _progress(progress, "Making %d pictures to move with the "
              "music..." % count)
    images, warnings, real = _make_pictures(
        topic, count, job_dir, image_runner=image_runner,
        stop_event=stop_event)
    if _is_stopped(stop_event):
        return _stopped("music", topic, job_dir)
    if real == 0 or not images:
        return _fail("music", topic, job_dir,
                     "I could not make any pictures for this music "
                     "video — a music video with no pictures is "
                     "just the tune, so no video was made.")
    each = max(MIN_SCENE_SECONDS, tune_seconds / len(images))
    durations = [each] * len(images)
    if _is_stopped(stop_event):
        return _stopped("music", topic, job_dir)
    _progress(progress, "Mixing the tune in...")
    mixed = mix_audio([], tune["path"], [],
                      Path(job_dir) / "soundtrack.wav",
                      music_gain=1.0, music_led=True)
    if not mixed.get("ok"):
        return _fail("music", topic, job_dir,
                     mixed.get("error") or
                     "I could not mix the soundtrack.")
    if _is_stopped(stop_event):
        return _stopped("music", topic, job_dir)
    _progress(progress, "Putting the video together — this is the "
              "slow part on this machine, a few minutes for a "
              "short video.")
    rendered = render_video(images, durations, mixed["path"],
                            Path(job_dir) / ("%s.mp4" % slugify(topic)),
                            ffmpeg=ffmpeg)
    if not rendered.get("ok"):
        return _fail("music", topic, job_dir,
                     rendered.get("error") or
                     "The video could not be put together.")
    return _done("music", topic, job_dir, rendered["path"],
                 len(images), sum(durations), warnings)


def _make_slideshow(topic, job_dir, image_runner, music_runner,
                    ffmpeg, base, progress, picture_count,
                    music_seconds, stop_event=None):
    if _is_stopped(stop_event):
        return _stopped("slideshow", topic, job_dir)
    count = picture_count or 5
    _progress(progress, "Making %d pictures for the slideshow..."
              % count)
    images, warnings, real = _make_pictures(
        topic, count, job_dir, image_runner=image_runner,
        stop_event=stop_event)
    if _is_stopped(stop_event):
        return _stopped("slideshow", topic, job_dir)
    if real == 0 or not images:
        return _fail("slideshow", topic, job_dir,
                     "I could not make any pictures for this "
                     "slideshow — a slideshow with no pictures is "
                     "nothing, so no video was made.")
    durations = [4.0] * len(images)
    _progress(progress, "Making a tune to go with the pictures...")
    audio_path = None
    tune = _make_tune(
        "gentle background music for a picture slideshow about %s"
        % topic, Path(job_dir) / "music.wav",
        music_seconds or 20, music_runner=music_runner)
    if isinstance(tune, dict) and tune.get("ok"):
        mixed = mix_audio([], tune["path"], [],
                          Path(job_dir) / "soundtrack.wav",
                          music_gain=1.0, music_led=True)
        if mixed.get("ok"):
            audio_path = mixed["path"]
        else:
            warnings.append("No music in this slideshow — %s."
                            % (mixed.get("error") or
                               "the soundtrack could not be mixed"))
    else:
        err = (tune.get("error") if isinstance(tune, dict)
               else None) or "the music slot gave no reason"
        warnings.append("No music in this slideshow — %s." % err)
    if _is_stopped(stop_event):
        return _stopped("slideshow", topic, job_dir)
    _progress(progress, "Putting the video together — this is the "
              "slow part on this machine, a few minutes for a "
              "short video.")
    rendered = render_video(images, durations, audio_path,
                            Path(job_dir) / ("%s.mp4" % slugify(topic)),
                            ffmpeg=ffmpeg)
    if not rendered.get("ok"):
        return _fail("slideshow", topic, job_dir,
                     rendered.get("error") or
                     "The video could not be put together.")
    return _done("slideshow", topic, job_dir, rendered["path"],
                 len(images), sum(durations), warnings)


def make_video(kind, topic, script_text=None, generate_fn=None,
               image_runner=None, music_runner=None, narrator=None,
               ffmpeg=None, base=None, progress=None,
               picture_count=None, music_seconds=None,
               job_dir=None, stop_event=None):
    """Make a video of ``kind`` ("explainer", "music" or
    "slideshow") about ``topic``. Returns {"ok", "path"/None,
    "scenes", "seconds", "detail", "warnings", "error",
    "job_dir"}. Never raises — a failure is a plain refusal
    and no mp4 is written."""
    kind = (kind or "explainer").strip().lower()
    topic = (topic or "").strip()
    if kind not in KINDS:
        return {"ok": False, "kind": kind, "topic": topic,
                "path": None, "scenes": 0, "seconds": None,
                "detail": "", "warnings": [],
                "error": ("I don't know the %r kind of video — I "
                          "make explainers that talk something "
                          "through, and picture videos that show it "
                          "step by step." % kind),
                "job_dir": ""}
    if not topic:
        return {"ok": False, "kind": kind, "topic": topic,
                "path": None, "scenes": 0, "seconds": None,
                "detail": "", "warnings": [],
                "error": ("I need a topic for the video — say what "
                          "it is about."),
                "job_dir": ""}
    gated = _gate(base)
    if gated:
        return {"ok": False, "kind": kind, "topic": topic,
                "path": None, "scenes": 0, "seconds": None,
                "detail": "", "warnings": [], "error": gated,
                "job_dir": ""}
    if ffmpeg_path(ffmpeg) is None:
        return {"ok": False, "kind": kind, "topic": topic,
                "path": None, "scenes": 0, "seconds": None,
                "detail": "", "warnings": [],
                "error": ("ffmpeg is not installed on this machine. "
                          + ffmpeg_install_note()),
                "job_dir": ""}
    job = Path(job_dir) if job_dir else _job_dir(base, slugify(topic))
    job.mkdir(parents=True, exist_ok=True)
    _write_status(job, {"ok": False, "kind": kind, "topic": topic,
                        "state": "running", "stage": "",
                        "detail": "", "warnings": [], "error": "",
                        "path": None, "scenes": 0, "seconds": None,
                        "job_dir": str(job)})

    def _stage(line):
        """One render stage, in plain words — into status.json
        as "stage" first, then to the caller's progress hook,
        so the file always describes the work happening right
        now. The GUI progress display (and `video status`)
        reads it from there. Never raises."""
        _write_status(job, {"ok": False, "kind": kind, "topic": topic,
                            "state": "running", "stage": line,
                            "detail": "", "warnings": [], "error": "",
                            "path": None, "scenes": 0, "seconds": None,
                            "job_dir": str(job)})
        _progress(progress, line)

    try:
        if kind == "explainer":
            return _make_explainer(
                topic, job, generate_fn, image_runner, music_runner,
                narrator, ffmpeg, base, _stage, script_text,
                stop_event=stop_event)
        if kind == "music":
            return _make_music_video(
                topic, job, image_runner, music_runner, ffmpeg,
                base, _stage, picture_count, music_seconds,
                stop_event=stop_event)
        return _make_slideshow(
            topic, job, image_runner, music_runner, ffmpeg,
            base, _stage, picture_count, music_seconds,
            stop_event=stop_event)
    except Exception as exc:
        return _fail(kind, topic, job,
                     "Something went wrong making the video (%s) — "
                     "no video file was made."
                     % exc.__class__.__name__)


def explain(topic, **kw):
    """An explainer video — make_video("explainer", ...). Kept
    for the explainers name."""
    return make_video("explainer", topic, **kw)


# -- Background + status --------------------------------------------

def make_video_background(kind, topic, **kw):
    """Start a video render in a background thread and return
    at once: {"started", "job_dir", "status_file", "kind",
    "topic"}. The result lands in job_dir/status.json — poll
    job_status(). The window never blocks. Never raises."""
    kind = (kind or "explainer").strip().lower()
    topic = (topic or "").strip()
    job = _job_dir(kw.get("base"), slugify(topic or "video"))
    _write_status(job, {"ok": False, "kind": kind, "topic": topic,
                        "state": "running", "stage": "",
                        "detail": "", "warnings": [], "error": "",
                        "path": None, "scenes": 0, "seconds": None,
                        "job_dir": str(job)})

    # The stop handle (Nov 15, Stage 2): the render checks
    # this event between steps, and "stop that" in chat sets
    # it through the cancel registry — the same stop that
    # pauses long-runs and asks a generation to stop. The
    # step in progress finishes first, then the render
    # stops with state "stopped" and no video file.
    stop_event = kw.pop("stop_event", None) \
        or threading.Event()
    try:
        from tools import cancel as _cancelmod
        _cancelmod.register_job(
            "video render", stop_event,
            "the video render of %r" % topic)
    except Exception:
        pass

    def _run():
        try:
            make_video(kind, topic, job_dir=job,
                       stop_event=stop_event, **kw)
        except Exception:
            _write_status(job, {
                "ok": False, "kind": kind, "topic": topic,
                "state": "failed",
                "detail": "", "warnings": [],
                "error": "The video render stopped unexpectedly — "
                         "no video file was made.",
                "path": None, "scenes": 0, "seconds": None,
                "job_dir": str(job)})
        finally:
            try:
                from tools import cancel as _cancelmod
                _cancelmod.unregister_job("video render")
            except Exception:
                pass

    threading.Thread(target=_run, daemon=True).start()
    return {"started": True, "kind": kind, "topic": topic,
            "job_dir": str(job),
            "status_file": str(job / "status.json")}


def explain_background(topic, **kw):
    """An explainer render in the background — see
    make_video_background."""
    return make_video_background("explainer", topic, **kw)


def job_status(job_dir):
    """The status.json of one job dir, or {"state":
    "unknown"}. Never raises."""
    try:
        data = json.loads((Path(job_dir) / "status.json")
                          .read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"state": "unknown"}
    except Exception:
        return {"state": "unknown"}


def jobs_status(base=None):
    """Every video job's status, newest first. Never raises."""
    out = []
    try:
        root = _videos_dir(base)
        if not root.is_dir():
            return out
        for job in sorted(root.iterdir(), reverse=True):
            if not job.is_dir():
                continue
            st = job_status(job)
            if st.get("state") == "unknown":
                continue
            out.append({"name": job.name,
                        "kind": st.get("kind") or "",
                        "topic": st.get("topic") or "",
                        "state": st.get("state") or "",
                        "stage": st.get("stage") or "",
                        "path": st.get("path") or "",
                        "detail": st.get("detail") or "",
                        "error": st.get("error") or "",
                        "job_dir": str(job)})
    except Exception:
        pass
    return out


def running_job(base=None):
    """The video job now rendering, if any — the newest job
    whose status.json says "running" — or None. The GUI
    progress display watches it. Never raises."""
    try:
        for job in jobs_status(base):
            if job.get("state") == "running":
                return job
    except Exception:
        pass
    return None


def list_videos(base=None):
    """Every finished mp4, newest first: {"name", "path",
    "seconds", "date"}. Duration comes from ffprobe when it
    is there, else None — never guessed. Never raises."""
    out = []
    try:
        root = _videos_dir(base)
        if not root.is_dir():
            return out
        probe = shutil.which("ffprobe")
        for mp4 in sorted(root.glob("*/*.mp4"), reverse=True):
            seconds = None
            if probe:
                try:
                    proc = subprocess.run(
                        [probe, "-v", "error", "-show_entries",
                         "format=duration", "-of",
                         "default=noprint_wrappers=1:nokey=1",
                         str(mp4)], capture_output=True, text=True,
                        timeout=30)
                    seconds = float((proc.stdout or "").strip())
                except Exception:
                    seconds = None
            out.append({"name": mp4.parent.name,
                        "path": str(mp4),
                        "seconds": seconds,
                        "date": mp4.parent.name.rsplit("-", 1)[-1]})
    except Exception:
        pass
    return out


# -- Chat -------------------------------------------------------------

def _result_reply(res):
    """A make_video result as one plain chat reply."""
    if not isinstance(res, dict):
        return "Something went wrong making the video — no video file was made."
    if res.get("ok"):
        reply = res.get("detail") or "Your video is ready."
        for w in (res.get("warnings") or []):
            reply += "\nNote: %s" % w
        reply += ("\nThe video is a file on this PC. Sharing or "
                  "posting it is up to you — I never send it "
                  "anywhere on my own.")
        return reply
    return res.get("error") or \
        "I could not make that video — no video file was made."


def _start_render(kind, topic, base, generate_fn, progress,
                  background, **kw):
    """Start a render, or say plainly one is already running.
    Returns the chat reply string. With background=True the
    render starts in a background thread and the reply arrives
    at once ("I'm making your video...") — the GUI progress
    display watches status.json and announces the finish in
    chat. With background=False the render runs here and the
    reply is the finished video (or the plain refusal). One
    video at a time, either way: a second ask while one
    renders is refused plainly, never queued silently. Never
    raises."""
    try:
        running = running_job(base)
        if running is not None:
            return ("I'm already making a %s about %s — one video "
                    "at a time. I'll tell you here when it's done."
                    % (KIND_NAMES.get(running.get("kind"), "video"),
                       running.get("topic") or "something"))
        if background:
            make_video_background(
                kind, topic, base=base, generate_fn=generate_fn,
                progress=progress, **kw)
            return ("I'm making your %s about %s — I'll tell you "
                    "here when it's done. It takes a while on this "
                    "machine, so I'll keep working in the "
                    "background."
                    % (KIND_NAMES.get(kind, "video"), topic))
        res = make_video(kind, topic, base=base,
                         generate_fn=generate_fn, progress=progress,
                         **kw)
        return _result_reply(res)
    except Exception:
        return ("I could not start that video — no video file "
                "was made.")


def handle_chat_turn(text, base=None, generate_fn=None,
                     progress=None, background=False, **kw):
    """A video ask in chat: 'make a video explaining X', 'make
    a music video for X', 'make a slideshow of X'. Returns
    the reply string, or None when the turn is not a video
    ask. An ask with no kind in it asks which kind instead
    of guessing, and remembers the ask until she answers.
    background=True starts the render in a background thread
    and returns at once — the GUI uses it, so the window
    stays free while the render runs. Never raises."""
    try:
        pending = load_pending(base)
        req = parse_video_request(text)
        if pending and req is not None:
            # A fresh full ask wins over the waiting one — the
            # old ask is forgotten, the new one is handled below.
            clear_pending(base)
            pending = None
        if pending:
            kind_word = _match_kind_word(text)
            if kind_word:
                topic = pending["topic"]
                clear_pending(base)
                return _start_render(kind_word, topic, base,
                                     generate_fn, progress,
                                     background, **kw)
            from tools import phrase_match as _pm
            if _pm.match_exact(text, ("never mind", "forget it",
                                      "cancel", "nevermind")):
                clear_pending(base)
            return None  # not an answer yet — the ask waits.
        if req is None:
            return None
        if req["kind"] == "ask_topic":
            return ("What should the video be about? Tell me the "
                    "topic — and whether you want an explainer "
                    "that talks it through, or a picture video "
                    "that shows it step by step.")
        if req["kind"] == "unclear":
            save_pending(req["topic"], base)
            return ("What kind of video should I make about %s — "
                    "an explainer that talks it through, or a "
                    "picture video that shows it step by step? "
                    "Say which one and I'll make it." % req["topic"])
        return _start_render(req["kind"], req["topic"], base,
                             generate_fn, progress, background,
                             **kw)
    except Exception:
        return None
