"""Music-generation model slot (V5) — MusicGen-small via transformers.

RESEARCH VERDICT (see the PC V7 image/music notes, same research):
- A runner CAN honestly work, but only on a modern PC and SLOWLY:
  MusicGen-small (300M params) makes a short instrumental clip on
  a GPU in seconds; on CPU the published figure is 10-30 minutes
  for an 8-second clip. On a modern multi-core CPU a short clip is
  a minutes-long wait — usable for "make a tune", not for live play.
- On the T430 it CANNOT honestly run: no AVX2, and even if it
  loaded, an autoregressive model at 50 tokens per second of audio
  on a dual-core Ivy Bridge would take far longer than the clip
  itself. The hardware gate (tools/gen_slots.py) refuses there,
  plainly.
- The model is downloaded separately and is NEVER bundled:
  transformers fp32 weights ~2.4 GB published (~0.84 GB in the
  native checkpoint; this slot uses the transformers conversion),
  plus torch + transformers libraries.
- SINGING: MusicGen does NOT sing. Its vocals were deliberately
  stripped from the training data, so it makes instrumental tunes
  only. Singing with lyrics is research-grade and rough — a
  stretch goal, NEVER promised. generate(vocals=True) refuses
  plainly.

Variants (the Models tab, "Music" dropdown): MusicGen-small is
the default; medium and large are the same family, bigger
downloads, and need a stronger PC (see VARIANTS). The pick lives
in self/model_picks.json under "music"; no pick, or "auto",
means MusicGen-small, exactly as before. A pick that is not a
MusicGen variant is refused plainly at pick time, and a stored
pick that stops being a known variant falls back to the default
and says so.

Switch (default OFF — registered in main.py and the GUI switch
list alongside the other switches):
  "music_gen": False
  Label: see SWITCH_LABEL below.

State machine (status()["state"]): not_loaded / loaded /
missing_model / missing_library / not_available_hardware /
disabled / unavailable. generate() NEVER invents audio: with no
model loaded it returns ok=False and writes no file.

Switches are read from self/switches.json (``switches_path`` is
a test hook only, same pattern as tools/voice.py). The master
switch is honoured too.
"""
import gc
import json
import math
import struct
import time
import wave
from pathlib import Path

from tools.gen_slots import (
    hardware_gate, missing_libraries, probe_hardware,
    silence_torchvision_warnings)

# The torchvision warnings (V36, Nov 18): transformers prints
# three of them when torchvision is not installed — they look
# like something is broken, when the PIL fallback works fine.
# Silence only those, before any heavy import runs.
silence_torchvision_warnings()

BASE = Path(__file__).resolve().parent.parent
SWITCHES_FILE = BASE / "self" / "switches.json"

SWITCH_MUSIC_GEN = "music_gen"
SWITCH_LABEL = ("Music — make a short tune from words (needs a downloaded "
                "music model + a modern PC; slow on CPU, minutes per "
                "short tune; says so plainly on old hardware like "
                "the T430)")
SWITCH_EXPLANATION = (
    "Makes a short tune from words, on this PC, offline, with a "
    "downloaded music model (MusicGen-small — short instrumental "
    "tunes, up to 30 seconds). It needs a modern PC with at least "
    "8 GB of RAM and AVX2, plus the model files downloaded first "
    "(about 2.4 GB, once), and even then it is slow on CPU — "
    "minutes for a short tune. On an old PC like the Lenovo T430 "
    "it cannot run, and this slot says so instead of pretending. "
    "It makes tunes, not songs with singing: MusicGen was trained "
    "without vocals, so singing is not something it can do. Off by "
    "default.")

MODEL_REPO = "facebook/musicgen-small"
# transformers conversion files. Sizes are approximate published
# figures, NOT verified by a download here — no size or sha256 is
# ever guessed into a verified-looking value. The Models screen
# records the real sha256 after a verified download.
MODEL_FILES = [
    "config.json",
    "generation_config.json",
    "pytorch_model.bin",
    "preprocessor_config.json",
]
MODEL_SIZE_APPROX_BYTES = 2_360_000_000  # ~2.4 GB transformers fp32 (approx.)
MODEL_SHA256 = None  # recorded after a verified download; never guessed.
MODEL_LICENSE = "CC-BY-NC 4.0 (weights — personal/non-commercial use only)"

# Pickable MusicGen variants (verified against the Hugging Face
# file lists, 2026-11-13 — only variants whose files were seen
# there are listed; the sizes are the published weight-file
# sizes). min_ram_gb is INFORMATION ONLY (V30): the size a
# variant is built for, never a refusal — every variant is
# offered on any RAM and the load is attempted. plain_name is
# what the owner sees (never the repo ID — "facebook/..." means
# nothing to anyone outside Hugging Face).
VARIANTS = {
    "musicgen-small": {
        "name": "MusicGen-small",
        "plain_name": ("MusicGen-small (by Meta) — short "
                       "instrumental tunes"),
        "label": "MusicGen-small (the default)",
        "repo": "facebook/musicgen-small",
        "dir": "musicgen-small",
        "files": MODEL_FILES,
        "size_approx_bytes": MODEL_SIZE_APPROX_BYTES,
        "min_ram_gb": 8,
        "license": MODEL_LICENSE,
    },
    "musicgen-medium": {
        "name": "MusicGen-medium",
        "plain_name": ("MusicGen-medium (by Meta) — richer "
                       "instrumental tunes"),
        "label": "MusicGen-medium (bigger, richer tunes)",
        "repo": "facebook/musicgen-medium",
        "dir": "musicgen-medium",
        "files": ["config.json", "generation_config.json",
                  "pytorch_model.bin", "preprocessor_config.json"],
        # pytorch_model.bin alone, as listed on the repo.
        "size_approx_bytes": 8_042_351_585,
        "min_ram_gb": 16,
        "license": MODEL_LICENSE,
    },
    "musicgen-large": {
        "name": "MusicGen-large",
        "plain_name": ("MusicGen-large (by Meta) — the biggest "
                       "instrumental tunes"),
        "label": "MusicGen-large (the biggest, needs a strong PC)",
        "repo": "facebook/musicgen-large",
        "dir": "musicgen-large",
        "files": ["config.json", "generation_config.json",
                  "preprocessor_config.json",
                  "pytorch_model-00001-of-00002.bin",
                  "pytorch_model-00002-of-00002.bin",
                  "pytorch_model.bin.index.json"],
        # The two weight shards together, as listed on the repo.
        "size_approx_bytes": 13_719_436_318,
        "min_ram_gb": 32,
        "license": MODEL_LICENSE,
    },
}
DEFAULT_VARIANT = "musicgen-small"
VARIANT_KEYS = list(VARIANTS)


def variant_for_pick(pick):
    """The variant dict for a pick key, or None.

    "" and "auto" mean the default variant; anything else must be
    an exact variant key — a GGUF filename or any other model name
    is not a music model and returns None.
    """
    if not pick or pick == "auto":
        return VARIANTS[DEFAULT_VARIANT]
    return VARIANTS.get(pick)


# --- Browsed folders (V19) -------------------------------------------
# A music model can also be a folder anywhere on the PC (the
# Browse… button), not just one of the three variants in
# models/. The stored pick is then the full folder path.
# The folder must look like a complete MusicGen folder: the
# three config files plus a weights file (one .bin, or the
# sharded pair named by the weights index).

MUSIC_BROWSED_REQUIRED = ["config.json", "generation_config.json",
                          "preprocessor_config.json"]


def dir_size_bytes(path):
    """Total bytes of the files under a folder, or 0 when it
    cannot be read. Never raises."""
    total = 0
    try:
        for p in Path(path).rglob("*"):
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:
                pass
    except Exception:
        return 0
    return total


def validate_browsed_dir(path):
    """(ok, files, error) for a browsed music folder: it must
    be a folder with the MusicGen config files and a weights
    file. files is the exact file list the runner checks at
    load time. Never raises."""
    try:
        d = Path(path)
        if not d.exists():
            return False, [], ("There is no folder at %s — nothing "
                               "changed." % path)
        if not d.is_dir():
            return False, [], ("%s is not a folder — nothing "
                              "changed." % path)
        missing = [f for f in MUSIC_BROWSED_REQUIRED
                   if not (d / f).is_file()]
        if missing:
            return False, [], ("That folder is missing %s — it does "
                               "not look like a MusicGen model folder."
                               % ", ".join(missing))
        if (d / "pytorch_model.bin").is_file():
            weights = ["pytorch_model.bin"]
        elif (d / "pytorch_model.bin.index.json").is_file():
            try:
                index = json.loads(
                    (d / "pytorch_model.bin.index.json").read_text())
                shards = sorted(set(
                    index.get("weight_map", {}).values()))
            except Exception:
                return False, [], ("That folder's weights index "
                                   "(pytorch_model.bin.index.json) "
                                   "could not be read — it does not "
                                   "look like a complete MusicGen "
                                   "model folder.")
            if not shards:
                return False, [], ("That folder's weights index "
                                   "names no weight files — it does "
                                   "not look like a complete "
                                   "MusicGen model folder.")
            missing_shards = [s for s in shards
                              if not (d / s).is_file()]
            if missing_shards:
                return False, [], ("That folder is missing its "
                                   "weights file(s) %s — it does not "
                                   "look like a complete MusicGen "
                                   "model folder."
                                   % ", ".join(missing_shards))
            weights = ["pytorch_model.bin.index.json"] + shards
        else:
            return False, [], ("That folder has no MusicGen weights "
                               "file (pytorch_model.bin) — it does "
                               "not look like a MusicGen model "
                               "folder.")
        return True, MUSIC_BROWSED_REQUIRED + weights, ""
    except Exception as e:
        return False, [], ("That folder could not be checked (%s) — "
                           "nothing changed." % e.__class__.__name__)


def _is_browsed_pick(value):
    """True when a stored pick value is a folder path, not a
    variant key: it contains a separator or a drive letter.
    Never raises."""
    try:
        if not isinstance(value, str) or not value:
            return False
        return ("/" in value or "\\" in value
                or (len(value) > 1 and value[1] == ":"))
    except Exception:
        return False


def _browsed_info(path):
    """The variant-shaped info dict for a browsed folder: the
    measured size, the validated file list, and an estimated
    RAM figure from the size (weights + 0.5 GB overhead + 2 GB
    headroom, at least 8 GB) — information only (V30), never a
    refusal. The licence is not known from the folder — the
    note says so. Never raises."""
    try:
        size = dir_size_bytes(path)
        need = size / 1024 ** 3 + 0.5 + 2.0
        _ok, files, _err = validate_browsed_dir(path)
        return {"name": Path(path).name + " (browsed folder)",
                "label": Path(path).name + " (a folder you picked)",
                "repo": "browsed folder",
                "dir": Path(path).name,
                "files": files,
                "size_approx_bytes": size,
                "min_ram_gb": max(8, math.ceil(need)),
                "license": ("unknown — a folder you picked "
                            "yourself; check the model's own "
                            "licence before sharing anything made "
                            "with it.")}
    except Exception:
        return dict(VARIANTS[DEFAULT_VARIANT])


def _stored_music_pick():
    """The stored music pick from self/model_picks.json, or "".

    Never raises: a missing or unreadable picks file just means
    no pick. (Read here, not via tools/model_picker — that module
    imports this one, so importing it back would be a cycle.)
    """
    try:
        data = json.loads(
            (BASE / "self" / "model_picks.json").read_text())
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    pick = data.get("music")
    return pick if isinstance(pick, str) else ""


def resolve_variant(variant=None, model_dir=None):
    """Resolve which MusicGen variant to use.

    Order: an explicit variant key, the stored pick, the basename
    of the model dir, then the default. Returns (key, variant
    dict, note) — the note names a stored pick that was not a
    known variant, so the runner can say plainly it fell back to
    the default instead of failing silently.
    """
    note = ""
    if variant:
        if _is_browsed_pick(variant):
            ok, _files, err = validate_browsed_dir(variant)
            if ok:
                return variant, _browsed_info(variant), note
            note = ("That music folder %s is not a complete music "
                    "model folder (%s) — using MusicGen-small "
                    "instead." % (variant, err))
            return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
        info = VARIANTS.get(variant)
        if info is None:
            note = ("Your music pick %r is not a music model I know — "
                    "using MusicGen-small instead." % variant)
            return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
        return variant, info, note
    stored = _stored_music_pick()
    if stored:
        if _is_browsed_pick(stored):
            ok, _files, err = validate_browsed_dir(stored)
            if ok:
                return stored, _browsed_info(stored), note
            if not Path(stored).exists():
                note = ("Your music pick %s is not there any more — "
                        "using MusicGen-small instead." % stored)
            else:
                note = ("Your music pick %s is not a complete music "
                        "model folder (%s) — using MusicGen-small "
                        "instead." % (stored, err))
            return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
        info = VARIANTS.get(stored)
        if info is not None:
            return stored, info, note
        note = ("Your music pick %r is not a music model I know — "
                "using MusicGen-small instead." % stored)
        return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
    if model_dir is not None:
        for key, info in VARIANTS.items():
            if info["dir"] == Path(model_dir).name:
                return key, info, note
    return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note


def default_model_dir(models_dir=None, variant=None):
    """The default model dir for a variant.

    With no variant given, the stored pick decides (or the
    default when nothing is picked). The dir name follows the
    variant, so a picked model never collides with the default's
    folder.
    """
    if variant is None:
        variant = _stored_music_pick() or DEFAULT_VARIANT
    if _is_browsed_pick(variant):
        return Path(variant)
    info = VARIANTS.get(variant) or VARIANTS[DEFAULT_VARIANT]
    base = Path(models_dir) if models_dir is not None else BASE / "models"
    return base / info["dir"]
SAMPLE_RATE = 32000
MAX_DURATION_SECONDS = 30  # MusicGen's own context cap: one pass, 30 s max.
DEFAULT_DURATION_SECONDS = 8
TOKENS_PER_SECOND = 50  # EnCodec: 50 autoregressive steps per second.
CAN_SING = False  # MusicGen does not sing. Ever. See module docstring.
REQUIRED_LIBRARIES = ("torch", "transformers")

# Estimated resident RAM when loaded: weights plus runtime
# overhead. An ESTIMATE, not a measurement.
ESTIMATED_RESIDENT_GB = round(
    MODEL_SIZE_APPROX_BYTES / 1024 ** 3 + 0.5, 2)

EXPLAIN = ("Tunes are made on this PC, offline, by a downloaded music "
           "model (MusicGen-small — short instrumental tunes, up to 30 "
           "seconds). It needs a modern PC with at least 8 GB of RAM "
           "and AVX2, plus the model files downloaded first, and even "
           "then it is slow on CPU — minutes for a short tune. On an "
           "old PC like the Lenovo T430 it cannot run, and this slot "
           "says so instead of pretending. It makes tunes, not songs "
           "with singing: MusicGen was trained without vocals, so "
           "singing is not something it can do.")


def model_files_present(model_dir, files=None):
    """True only when the folder looks complete. A half-downloaded
    folder counts as missing, never as loadable. `files` defaults
    to the default variant's files; a picked variant checks its
    own list."""
    d = Path(model_dir)
    return all((d / f).exists() for f in (MODEL_FILES if files is None
                                          else files))


def _read_switches(switches_path=None):
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _real_pipeline_factory(model_dir):
    """The production factory: transformers, local files only, CPU.
    Returns a small object with generate_audio(prompt, duration_s)
    -> (samples_list_float, sample_rate)."""
    import torch
    from transformers import AutoProcessor, MusicgenForConditionalGeneration
    # The transformers import creates its log handlers — the
    # torchvision-warning filter must be re-attached to them now.
    from tools.gen_slots import silence_torchvision_warnings
    silence_torchvision_warnings()

    processor = AutoProcessor.from_pretrained(str(model_dir),
                                              local_files_only=True)
    model = MusicgenForConditionalGeneration.from_pretrained(
        str(model_dir), torch_dtype=torch.float32, local_files_only=True)
    model = model.to("cpu")

    class _Pipeline:
        def generate_audio(self, prompt, duration_s):
            inputs = processor(text=[prompt], padding=True,
                               return_tensors="pt")
            max_tokens = int(duration_s * TOKENS_PER_SECOND)
            with torch.no_grad():
                out = model.generate(**inputs, max_new_tokens=max_tokens)
            audio = out[0, 0].cpu().numpy()
            return [float(v) for v in audio], SAMPLE_RATE

    return _Pipeline()


def _write_wav(path, samples, sample_rate):
    """Write mono 16-bit PCM WAV with the stdlib only (no scipy)."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = b"".join(struct.pack("<h", max(-32768, min(32767,
                        int(round(v * 32767))))) for v in samples)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(frames)
    return out


class MusicRunner:
    """One music-model slot: load on use, release when done.

    ``switches_path`` is a test hook only; production passes none
    and the real self/switches.json is read. ``pipeline_factory``
    is test-only injection: a callable taking a model dir and
    returning an object with generate_audio(prompt, duration_s)
    -> (samples, sample_rate). Production passes None and gets the
    real transformers pipeline. When a factory is injected the
    library check is skipped — the injected factory supplies the
    pipeline, so torch / transformers need not be installed for
    the test to exercise the load / generate / release path. The
    production path always checks the libraries.
    """

    def __init__(self, model_dir=None, switches_path=None,
                 pipeline_factory=None, hardware_probe=None, variant=None):
        self.variant_key, self.variant, self._pick_note = resolve_variant(
            variant=variant, model_dir=model_dir)
        self.model_dir = (Path(model_dir) if model_dir
                          else default_model_dir(variant=self.variant_key))
        self.switches_path = switches_path
        self._factory = pipeline_factory or _real_pipeline_factory
        self._factory_injected = pipeline_factory is not None
        self._probe = hardware_probe
        self._pipe = None
        self._load_attempted = False
        self._load_error = ""
        self._load_seconds = None
        self._last = None
        # Resident size follows the picked variant, not the default:
        # weights plus the same 0.5 GB runtime overhead the module
        # estimate uses.
        self.estimated_resident_gb = round(
            self.variant["size_approx_bytes"] / 1024 ** 3 + 0.5, 2)

    @property
    def loaded(self):
        return self._pipe is not None

    @property
    def load_error(self):
        return self._load_error

    @property
    def can_sing(self):
        return CAN_SING

    def _switch_off_reason(self):
        s = _read_switches(self.switches_path)
        if not s.get("master", True):
            return "Master switch is OFF — music is off. Turn the Master switch on in the Switches tab."
        if not s.get(SWITCH_MUSIC_GEN, False):
            return ("The Music switch is off (Switches tab). Turn it "
                    "on to make tunes.")
        return None

    def status(self):
        """Plain status for the Models screen. Never raises."""
        repo = self.variant["repo"]
        name = self.variant["name"]
        plain = self.variant.get("plain_name") or name
        size_gb = self.variant["size_approx_bytes"] / 1024 ** 3
        note = (self._pick_note + " " if self._pick_note else "")
        if self._pipe is not None:
            return {"state": "loaded", "ok": True,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir),
                    "detail": (note + f"{name} loaded "
                               f"({self._load_seconds:.1f} s to load). Ready "
                               f"to make tunes up to {MAX_DURATION_SECONDS} s "
                               "(instrumental only — it cannot sing)."),
                    "error": "", "explain": EXPLAIN}
        reason = self._switch_off_reason()
        if reason is not None:
            return {"state": "disabled", "ok": False,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir), "detail": reason,
                    "error": reason, "explain": EXPLAIN}
        ok, reasons = hardware_gate(self._probe or probe_hardware())
        if not ok:
            detail = "This PC cannot run the music model: " + " ".join(reasons)
            return {"state": "not_available_hardware", "ok": False,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir),
                    "detail": detail, "error": detail, "explain": EXPLAIN}
        if not self._factory_injected:
            missing = missing_libraries(*REQUIRED_LIBRARIES)
            if missing:
                # V36, Nov 18: the music libraries are the same
                # torch + transformers the picture install
                # provides — they install themselves automatically
                # on the first tune request (see load()), so the
                # Models screen only reports that, never a pip
                # command. The pip command appears only when
                # that install itself fails (image_gen's failure
                # detail names the venv command).
                detail = (f"Music libraries missing: {', '.join(missing)}. "
                          "They download automatically the first time "
                          "you ask for a tune (about 200 MB, a few "
                          "minutes). No need to install anything by "
                          "hand.")
                return {"state": "missing_library", "ok": False,
                        "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                        "model_dir": str(self.model_dir),
                        "detail": detail, "error": detail,
                        "explain": EXPLAIN}
        if not model_files_present(self.model_dir, self.variant["files"]):
            detail = (note + f"No music model downloaded yet "
                      f"({self.model_dir}). Download {name} first — about "
                      f"{size_gb:.1f} GB, once, then it works offline. "
                      f"Get it from https://huggingface.co/{repo} "
                      f"and put its files in {self.model_dir} (see "
                      "MODEL_GUIDE.md).")
            return {"state": "missing_model", "ok": False,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir),
                    "detail": detail, "error": detail, "explain": EXPLAIN}
        if self._load_attempted:
            return {"state": "unavailable", "ok": False,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir),
                    "detail": self._load_error, "error": self._load_error,
                    "explain": EXPLAIN}
        return {"state": "not_loaded", "ok": False,
                "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                "model_dir": str(self.model_dir),
                "detail": note + "Music model downloaded but not loaded yet.",
                "error": "", "explain": EXPLAIN}

    def load(self):
        """Returns (ok, detail). A failed load is cached, never
        retried on every tune; release() clears it for a retry."""
        if self._pipe is not None:
            return True, "Music model already loaded."
        if self._load_attempted:
            return False, self._load_error
        # A real tune request starts the automatic library
        # install (status() only reports — it never downloads):
        # the picture installer provides torch + transformers,
        # so music rides it. "installing" is not a failure —
        # the background install is still running, so it is NOT
        # cached: the next request re-checks and finds the
        # libraries installed once it finishes.
        if (not self._factory_injected
                and missing_libraries(*REQUIRED_LIBRARIES)):
            from tools import image_gen as _image_gen
            _state, _detail = _image_gen.picture_libraries_state(
                start=True)
            if _state != "ready":
                return False, _detail
        st = self.status()
        if st["state"] != "not_loaded":
            # A gate state (switch off, missing
            # model, no hardware) is NOT a failed load and must
            # not be cached as one — same stale-reason trap as
            # the picture runner (see tools/image_gen.py): the
            # owner may fix the cause right after, and the next
            # ask must see the fixed state.
            return False, st["detail"]
        self._load_attempted = True
        try:
            t0 = time.perf_counter()
            self._pipe = self._factory(self.model_dir)
            self._load_seconds = time.perf_counter() - t0
            return True, (f"{self.variant['name']} music model loaded "
                          f"({self._load_seconds:.1f} s).")
        except Exception as exc:
            self._pipe = None
            self._load_error = (f"Music model failed to load "
                                f"({exc.__class__.__name__}: {exc}) — no "
                                "tunes can be made until it loads.")
            return False, self._load_error

    def release(self):
        """Unload the pipeline (frees the ~2.4 GB). Model files on
        disk are never touched."""
        try:
            if self._pipe is not None:
                del self._pipe
        except Exception:
            pass
        self._pipe = None
        self._load_attempted = False
        self._load_error = ""
        self._load_seconds = None
        gc.collect()

    def generate(self, prompt, output_path,
                 duration_s=DEFAULT_DURATION_SECONDS, vocals=False):
        """Make one tune from words. Load-on-use. Returns {"ok",
        "path"/None, "error", "seconds", ...}. Never writes a file
        when it cannot honestly generate, and never touches the
        network. Duration is clamped to 1-30 s (MusicGen's own cap)."""
        prompt = (prompt or "").strip()
        if not prompt:
            return {"ok": False, "path": None, "seconds": None,
                    "error": "I need some words to make a tune from — "
                             "the prompt was empty."}
        if vocals:
            return {"ok": False, "path": None, "seconds": None,
                    "error": ("I can't sing — MusicGen was trained without "
                              "vocals, so it makes instrumental tunes only. "
                              "Singing with lyrics is research-grade and "
                              "rough, not something this slot can do.")}
        if len(prompt) > 500:
            prompt = prompt[:500]
        try:
            duration_s = float(duration_s)
        except Exception:
            duration_s = float(DEFAULT_DURATION_SECONDS)
        duration_s = max(1.0, min(float(MAX_DURATION_SECONDS), duration_s))
        ok, detail = self.load()
        if not ok:
            return {"ok": False, "path": None, "seconds": None,
                    "error": detail}
        try:
            t0 = time.perf_counter()
            samples, sample_rate = self._pipe.generate_audio(prompt, duration_s)
            if not samples:
                return {"ok": False, "path": None, "seconds": None,
                        "error": "The music model returned no audio — no "
                                 "tune was made."}
            out = _write_wav(output_path, samples, sample_rate)
            seconds = time.perf_counter() - t0
            self._last = {"prompt": prompt, "path": str(out),
                          "duration_s": duration_s,
                          "sample_rate": int(sample_rate),
                          "seconds": seconds,
                          "model_repo": self.variant["repo"]}
            return {"ok": True, "path": str(out), "seconds": seconds,
                    "error": "", "duration_s": duration_s,
                    "sample_rate": int(sample_rate),
                    "model_repo": self.variant["repo"]}
        except Exception as exc:
            return {"ok": False, "path": None, "seconds": None,
                    "error": (f"Tune generation failed "
                              f"({exc.__class__.__name__}: {exc}) — no "
                              "tune was made.")}

    @property
    def last_generation(self):
        return dict(self._last) if self._last else None


# -- process-wide singleton (the app holds one music slot) ---------
_instance = None


def get_music_runner():
    global _instance
    if _instance is None:
        _instance = MusicRunner()
    return _instance


def reset_music_runner():
    global _instance
    if _instance is not None:
        _instance.release()
    _instance = None


def music_status(switches_path=None, runner=None):
    """Diagnostics-row content for the Models screen (never raises)."""
    r = runner if runner is not None else get_music_runner()
    if switches_path is not None:
        r.switches_path = switches_path
    st = r.status()
    name = r.variant["name"]
    if st["ok"]:
        fix = ""
    elif st["state"] in ("missing_model", "not_loaded"):
        fix = ("WHAT: " + st["detail"] + "\nWHERE: Models tab, "
               f"Music slot ({name}).\nWHAT TO DO: Download the "
               "model first, then turn the Music switch on.")
    else:
        fix = ("WHAT: " + st["detail"] + "\nWHERE: Models tab, "
               f"Music slot ({name}).\nWHAT TO DO: See the detail "
               "above — on an old PC like the T430 this slot honestly "
               "cannot run.")
    return {"ok": st["ok"], "state": st["state"], "detail": st["detail"],
            "explain": EXPLAIN, "model_repo": st["model_repo"],
            "variant": st["variant"],
            "model_dir": str(r.model_dir), "can_sing": CAN_SING,
            "fix": fix}


def handle_chat_turn(text, switches=None, base=None):
    """A tune ask in chat: "make a tune about rain", "make me
    some music about the rain". The tune lands in runs/ and
    the reply names the file. Forgiving (Nov 14): politeness
    around the ask lands, and a negation before the verb
    refuses it. With the music_gen switch off, or no model
    installed, the refusal is plain — never a fake file.
    Never raises."""
    import re as _re
    import time as _time
    try:
        from tools import phrase_match as _pm
        sw = dict(switches or {})
        if not sw.get("music_gen"):
            stripped0 = _pm.strip_politeness_keep_case(text or "")
            if not _re.search(
                    r"\b(?:make|compose|generate|create)\s+"
                    r"(?:me\s+)?(?:a\s+|an\s+|some\s+)?(?:tune|"
                    r"song|melody|music)\b", stripped0, _re.I):
                return None
            return ("The music_gen switch is OFF — turn it on "
                    "first.")
        stripped = _pm.strip_politeness_keep_case(text or "")
        m = _re.search(
            r"\b(?:make|compose|generate|create)\s+(?:me\s+)?"
            r"(?:a\s+|an\s+|some\s+)?(?:tune|song|melody|music)"
            r"\s+(?:about\s+|of\s+|for\s+)?(.+?)\s*$", stripped,
            _re.I)
        if not m:
            m0 = _re.search(
                r"\b(?:make|compose|generate|create)\s+(?:me\s+)?"
                r"(?:a\s+|an\s+|some\s+)?(?:tune|song|melody|"
                r"music)\s*$", stripped, _re.I)
            if m0 and not _pm.negated_before(stripped, m0.start()):
                return ("What should the tune be about?")
            return None
        if _pm.negated_before(stripped, m.start()):
            return None
        prompt = m.group(1).strip().strip("\"'")
        if not prompt:
            return ("What should the tune be about?")
        root = Path(base) if base else BASE
        out_dir = root / "runs"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = _time.strftime("%Y%m%d-%H%M%S")
        out = str(out_dir / ("music-%s.wav" % stamp))
        runner = get_music_runner()
        result = runner.generate(prompt, out, duration_s=10)
        if not isinstance(result, dict) or not result.get("ok"):
            err = result.get("error") if isinstance(result, dict) \
                else "no reason given"
            return ("I could not make that tune (%s)." % (err or
                    "no reason given"))
        return ("Tune saved to %s." % result.get("path") or out)
    except Exception:
        return None
