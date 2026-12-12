"""Picture-generation model slot (V5) — SD 1.5 via diffusers.

This slot runs on its own engine (diffusers / PyTorch), NOT
the brain runner: the installer choice between llama and
GPT4All does not change it, and it never touches a GGUF file.
On the T430 it still cannot run (see below) — that is the
hardware gate, not the runner choice.

RESEARCH VERDICT (see the PC V7 image/music notes, same research):
- A runner CAN honestly work, but only on a modern PC: SD 1.5
  (runwayml/stable-diffusion-v1-5, 20-25 inference steps, same
  0.86B UNet as SD Turbo) makes a 512x512 picture in 2-5 minutes
  on a modern desktop CPU — usable, but slow. SD Turbo is the
  fast option (1 step, ~8 s of plain PyTorch on a 2021 i7-12700,
  published FastSD CPU numbers; ~2 s with OpenVINO).
- On the T430 it CANNOT honestly run: no AVX2 (PyTorch CPU wheels
  need it), dual-core Ivy Bridge, unknown RAM. The hardware gate
  (tools/gen_slots.py) refuses there, plainly, before anything is
  loaded.
- **Variants (the Models tab, "Picture" dropdown):** SD 1.5 is
  the default (V37, Nov 19 — the lightest real model, it runs
  on 2 GB cards at 512x512); SD Turbo, SDXL Turbo, and SDXL base
  are offered too (see VARIANTS) — same kind of model, bigger
  pictures or more detail, and a stronger PC to run them. Each variant is offered
  as a folder AND as one single .safetensors file (V33):
  "sd-1-5-single" is the same model as one file, and a
  .safetensors/.ckpt file browsed to from anywhere on the PC
  works too. The file loads with diffusers from_single_file,
  the folder with from_pretrained — one slot, one loader, one
  variant list, never two. The pick lives in
  self/model_picks.json under "picture"; no pick, or "auto",
  means SD 1.5 (V37: the default changed from SD Turbo). A pick
  that is not a picture model is refused plainly at pick time,
  and a stored pick that stops being a known variant falls back
  to the default and says so.
- The model is downloaded separately and is NEVER bundled: ~4.3 GB
  for the diffusers folder (or one single file, 4.0–6.5 GB —
  see each variant's "single_file"), plus ~2 GB of torch +
  diffusers libraries installed once.

Switch (default OFF — registered in main.py and the GUI switch
list alongside the other switches):
  "image_gen": False
  Label: see SWITCH_LABEL below.

State machine (status()["state"]): not_loaded / loaded /
missing_model / damaged_model / missing_library /
not_available_hardware / disabled / unavailable (a load was
attempted and failed).
generate() NEVER invents a picture: with no model loaded it
returns ok=False and writes no file. The only pictures this
module ever writes are ones a real pipeline produced (or, in
tests only, an injected pipeline_factory — production always
uses the real diffusers import, local files only, no network).

Switches are read from self/switches.json (``switches_path`` is
a test hook only, same pattern as tools/voice.py). The master
switch is honoured too: master off
reads as disabled, whatever the picture switch says.
"""
import contextlib
import gc
import json
import math
import os
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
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

SWITCH_IMAGE_GEN = "image_gen"
SWITCH_LABEL = ("Pictures — make a picture from words (needs a downloaded "
                "picture model + a modern PC; says so plainly on old "
                "hardware like the T430)")
SWITCH_EXPLANATION = (
    "Makes a picture from words, on this PC, offline, with a "
    "downloaded picture model (SD 1.5 — 20-25 steps, minutes a "
    "picture on CPU, about 512x512). It needs a modern PC with "
    "at least 8 GB of RAM and AVX2, plus the model downloaded "
    "first — as a folder or as one single file (about 4.3 GB, "
    "once). "
    "On an old PC like the Lenovo T430 it cannot run, and this slot "
    "says so instead of pretending. Off by default.")

# Primary (default) model (V37, Nov 19): SD 1.5 pruned
# (runwayml/stable-diffusion-v1-5, single file
# v1-5-pruned-emaonly.safetensors, 4,265,146,304 B) — the
# lightest real picture model (UNet 1.72 GB fp16, runs on 2 GB
# cards at 512x512), 20-25 steps, minutes a picture on CPU.
# Sizes are approximate published figures (diffusers folder on
# disk), NOT verified by a download here — no size or sha256 is
# ever guessed into a verified-looking value. The Models screen
# records the real sha256 after a verified download.
MODEL_REPO = "runwayml/stable-diffusion-v1-5"
MODEL_FILES = [
    "model_index.json",
    "unet/diffusion_pytorch_model.safetensors",
    "text_encoder/model.safetensors",
    "vae/diffusion_pytorch_model.safetensors",
    "scheduler/scheduler_config.json",
    "tokenizer/tokenizer_config.json",
]
MODEL_SIZE_APPROX_BYTES = 4_270_000_000  # ~4.3 GB diffusers folder (approx.)
MODEL_SHA256 = None  # recorded after a verified download; never guessed.
# Folder weight-file sizes, exact bytes (Nov 24, 2026 — verified
# against the live Hugging Face file list for each repo, the
# same check the audit did on 2026-11-13). A folder whose
# weight files are not exactly these sizes is a download cut
# short, and model_files_whole() refuses it at the gate instead
# of letting the load detonate on a meta tensor. The LFS oids
# (which ARE the files' SHA-256 by format) are recorded as
# candidates in the fix log, not enforced here — the same
# candidates-only rule the single-file sha256_candidate fields
# follow (only SSD-1B's single file has a pinned sha256, by
# order). A repo not listed here (a browsed folder) is checked
# by its safetensors headers only, never by size.
FOLDER_WEIGHT_SIZES = {
    "runwayml/stable-diffusion-v1-5": {
        "unet/diffusion_pytorch_model.safetensors": 3438167540,
        "text_encoder/model.safetensors": 492265874,
        "vae/diffusion_pytorch_model.safetensors": 334643276,
    },
    "stabilityai/sd-turbo": {
        "unet/diffusion_pytorch_model.safetensors": 3463726504,
        "text_encoder/model.safetensors": 1361596304,
        "vae/diffusion_pytorch_model.safetensors": 334643268,
    },
    "stabilityai/sdxl-turbo": {
        "unet/diffusion_pytorch_model.safetensors": 10270077736,
        "text_encoder/model.safetensors": 492265168,
        "text_encoder_2/model.safetensors": 2778702264,
        "vae/diffusion_pytorch_model.safetensors": 334643268,
    },
    "stabilityai/stable-diffusion-xl-base-1.0": {
        "unet/diffusion_pytorch_model.safetensors": 10270077736,
        "text_encoder/model.safetensors": 492265168,
        "text_encoder_2/model.safetensors": 2778702264,
        "vae/diffusion_pytorch_model.safetensors": 334643268,
    },
    "segmind/SSD-1B": {
        "unet/diffusion_pytorch_model.safetensors": 5325459760,
        "text_encoder/model.safetensors": 492265880,
        "text_encoder_2/model.safetensors": 2778702976,
        "vae/diffusion_pytorch_model.safetensors": 334643268,
    },
}
MODEL_LICENSE = "CreativeML Open RAIL++-M"
MODEL_STEPS = 25
MODEL_GUIDANCE = 7.5
DEFAULT_SIZE = 512
# V37 (Nov 19): accelerate is REQUIRED, not optional. Without
# it diffusers cannot use its low-memory load path, and a
# folder-form load peaks ~6 GB and dies out of memory (a friend
# hit exactly that making a cat picture). accelerate installs
# with the rest of the picture libraries on first picture use
# (install_picture_libraries / _picture_venv_command below).
REQUIRED_LIBRARIES = ("torch", "torchvision", "diffusers",
                      "transformers", "accelerate")

# The file list for SDXL models: two text encoders and two
# tokenizers instead of one. (The unet weight and the second
# text encoder's weight were verified on the repo file lists,
# 2026-11-13; the rest follows the same diffusers layout as
# MODEL_FILES above.)
SDXL_FILES = [
    "model_index.json",
    "unet/diffusion_pytorch_model.safetensors",
    "text_encoder/model.safetensors",
    "text_encoder_2/model.safetensors",
    "vae/diffusion_pytorch_model.safetensors",
    "scheduler/scheduler_config.json",
    "tokenizer/tokenizer_config.json",
    "tokenizer_2/tokenizer_config.json",
]

# Pickable picture models (verified against the Hugging Face file
# lists, 2026-11-13 — only models whose layout was seen there are
# listed). min_ram_gb is INFORMATION ONLY (V30): the size a model
# is built for, never a refusal — every model is offered on any
# RAM and the load is attempted. plain_name is what the owner sees
# (never the repo ID). Steps/guidance are the model's honest
# defaults; default_size is the picture size used when no size is
# asked for.
VARIANTS = {
    "sd-turbo": {
        "name": "SD Turbo",
        "plain_name": ("SD Turbo (by Stability AI) — pictures "
                       "from words"),
        "label": "SD Turbo (fast, 1 step)",
        "repo": "stabilityai/sd-turbo",
        "dir": "sd-turbo",
        "files": MODEL_FILES,
        "size_approx_bytes": 4_100_000_000,  # ~4.1 GB diffusers folder
        "steps": 1, "guidance": 0.0,
        "default_size": DEFAULT_SIZE, "min_ram_gb": 8,
        "license": MODEL_LICENSE,
        "form": "folder",
        "family": "sd15",
        # The same model as ONE file (V33): a single
        # .safetensors checkpoint that loads with diffusers
        # from_single_file, instead of the folder above.
        # Verified against the live repo file list 2026-11-17.
        # sha256 stays None until a real download is verified
        # — the LFS oid is a CANDIDATE only (the LFS record's
        # oid is the file's SHA-256 by format, but it is not
        # pinned here until a download proves it).
        "single_file": {
            "file": "sd_turbo.safetensors",
            "bytes": 5214561328,
            "url": ("https://huggingface.co/stabilityai/sd-turbo/"
                    "resolve/main/sd_turbo.safetensors"),
            "sha256": None,
            "sha256_candidate": "3f067a1b943cf162f2b8f8588f6cf5824bd5b4c7d1d88d87164b9ca123616549",
        },
    },
    "sd-1-5": {
        "name": "SD 1.5",
        "plain_name": ("SD 1.5 (by RunwayML) — pictures from words"),
        "label": "SD 1.5 (the default — slower, more detailed — 25 steps)",
        "repo": "runwayml/stable-diffusion-v1-5",
        "dir": "stable-diffusion-v1-5",
        "files": MODEL_FILES,
        "size_approx_bytes": MODEL_SIZE_APPROX_BYTES,
        "steps": MODEL_STEPS, "guidance": MODEL_GUIDANCE,
        "default_size": 512, "min_ram_gb": 8,
        "license": "CreativeML Open RAIL++-M",
        "form": "folder",
        "family": "sd15",
        # One file (V33) — same rules as SD Turbo's above.
        "single_file": {
            "file": "v1-5-pruned-emaonly.safetensors",
            "bytes": 4265146304,
            "url": ("https://huggingface.co/runwayml/"
                    "stable-diffusion-v1-5/resolve/main/"
                    "v1-5-pruned-emaonly.safetensors"),
            "sha256": None,
            "sha256_candidate": "6ce0161689b3853acaa03779ec93eafe75a02f4ced659bee03f50797806fa2fa",
        },
    },
    "sdxl-turbo": {
        "name": "SDXL Turbo",
        "plain_name": ("SDXL Turbo (by Stability AI) — bigger "
                       "pictures from words"),
        "label": "SDXL Turbo (bigger pictures, 1 step)",
        "repo": "stabilityai/sdxl-turbo",
        "dir": "sdxl-turbo",
        "files": SDXL_FILES,
        "size_approx_bytes": 13_000_000_000,
        "steps": 1, "guidance": 0.0,
        "default_size": 1024, "min_ram_gb": 16,
        "license": "CreativeML Open RAIL++-M",
        "form": "folder",
        "family": "sdxl",
        # One file (V33) — the fp16 checkpoint, half the size
        # of the full-precision one, same pictures. (The
        # full-precision sd_xl_turbo_1.0.safetensors,
        # 13,875,761,366 B, exists in the repo as the
        # alternative.)
        "single_file": {
            "file": "sd_xl_turbo_1.0_fp16.safetensors",
            "bytes": 6938081905,
            "url": ("https://huggingface.co/stabilityai/sdxl-turbo/"
                    "resolve/main/sd_xl_turbo_1.0_fp16.safetensors"),
            "sha256": None,
            "sha256_candidate": "e869ac7d6942cb327d68d5ed83a40447aadf20e0c3358d98b2cc9e270db0da26",
        },
    },
    "sdxl-base": {
        "name": "SDXL base",
        "plain_name": ("SDXL base (by Stability AI) — bigger "
                       "pictures from words"),
        "label": "SDXL base (bigger pictures, 30 steps)",
        "repo": "stabilityai/stable-diffusion-xl-base-1.0",
        "dir": "stable-diffusion-xl-base-1.0",
        "files": SDXL_FILES,
        "size_approx_bytes": 13_000_000_000,
        "steps": 30, "guidance": 7.5,
        "default_size": 1024, "min_ram_gb": 16,
        "license": "CreativeML Open RAIL++-M",
        "form": "folder",
        "family": "sdxl",
        # One file (V33) — same rules as SD Turbo's above.
        "single_file": {
            "file": "sd_xl_base_1.0.safetensors",
            "bytes": 6938078334,
            "url": ("https://huggingface.co/stabilityai/"
                    "stable-diffusion-xl-base-1.0/resolve/main/"
                    "sd_xl_base_1.0.safetensors"),
            "sha256": None,
            "sha256_candidate": "31e35c80fc4829d14f90153f4c74cd59c90b779f6afe05a74cd6120b893f7e5b",
        },
    },
    "ssd-1b": {
        # Suggested picture choice (V36, Bunny Nov 18: "add it
        # as a suggestion" — offered, never forced; the default
        # is SD 1.5). Segmind's SSD-1B: a distilled 50%
        # smaller SDXL, 60% faster, same SDXL pipeline
        # (StableDiffusionXLPipeline, fp16). Verified against
        # the live repo file list 2026-11-18: the diffusers
        # folder layout is there (model_index.json, unet, two
        # text encoders, vae, scheduler, two tokenizers), and
        # the single file below is the one checkpoint. The card
        # gives no step count — 30 follows the SDXL-base
        # default it was distilled from. Guidance 9.0 and
        # negative prompting are the card's own recommendation
        # ("Please do use negative prompting, and a CFG around
        # 9.0 for the best quality!").
        "name": "SSD-1B",
        "plain_name": ("SSD-1B (by Segmind) — bigger pictures "
                       "from words, distilled SDXL"),
        "label": "SSD-1B (bigger pictures, distilled SDXL — 30 steps)",
        "repo": "segmind/SSD-1B",
        "dir": "SSD-1B",
        "files": SDXL_FILES,
        "size_approx_bytes": 8_900_000_000,
        "steps": 30, "guidance": 9.0,
        "default_size": 1024, "min_ram_gb": 8,
        "license": "Apache 2.0",
        "form": "folder",
        "family": "sdxl",
        # One file — the recommended form for this model: the
        # single checkpoint, loaded with from_single_file.
        # SHA-256 PINNED from the Hugging Face API (the LFS oid
        # for SSD-1B.safetensors, fetched 2026-11-18) — the
        # deliberate exception to the candidates-only rule the
        # other four follow (their sha256 stays None until a
        # real download proves it). The LFS oid IS the file's
        # SHA-256 by format, and this pin was ordered for this
        # file; a download that does not match it is refused
        # as the wrong file, never loaded.
        "single_file": {
            "file": "SSD-1B.safetensors",
            "bytes": 4465671506,
            "url": ("https://huggingface.co/segmind/SSD-1B/"
                    "resolve/main/SSD-1B.safetensors"),
            "sha256": "0bf1ce6b065a6b969ab02dc8e8fa21eb20ee189b10935c49ce68c77a7e432c1c",
        },
    },
}
DEFAULT_VARIANT = "sd-1-5"
VARIANT_KEYS = list(VARIANTS)

# The single-file form (V33). A variant's single-file pick is
# its key plus this suffix ("sd-turbo-single"), and a browsed
# single-file checkpoint is any path ending in one of these
# suffixes. There is ONE picture slot and ONE loader: the file
# form joins the folder form inside the existing slot — no
# second slot, no second loader, no second variant list.
SINGLE_FILE_SUFFIX = "-single"
SINGLE_FILE_SUFFIXES = (".safetensors", ".ckpt")


def single_key_for(variant_key):
    """The single-file pick key for a variant key, or None when
    the variant has no single file (all five have one today)."""
    info = VARIANTS.get(variant_key)
    if info is None or "single_file" not in info:
        return None
    return variant_key + SINGLE_FILE_SUFFIX


def is_single_file_key(pick):
    """True when a pick is a variant's single-file key
    ("sd-turbo-single"). Never raises."""
    try:
        if not isinstance(pick, str) or not pick:
            return False
        if not pick.endswith(SINGLE_FILE_SUFFIX):
            return False
        base = pick[:-len(SINGLE_FILE_SUFFIX)]
        return base in VARIANTS and "single_file" in VARIANTS[base]
    except Exception:
        return False


def _is_single_file_pick(value):
    """True when a stored pick value is a single-file checkpoint
    path (ends .safetensors/.ckpt). Never raises."""
    try:
        if not isinstance(value, str) or not value:
            return False
        return value.lower().endswith(SINGLE_FILE_SUFFIXES)
    except Exception:
        return False


def picture_choice_keys():
    """The Models-tab dropdown keys for the Picture slot: each
    variant as a folder, then as a single file. One list, one
    dropdown — the file form is offered from the same entry
    as the folder form."""
    keys = []
    for key in VARIANT_KEYS:
        keys.append(key)
        single = single_key_for(key)
        if single is not None:
            keys.append(single)
    return keys


def validate_browsed_file(path):
    """(ok, error) for a browsed single-file checkpoint: it
    must exist and end .safetensors/.ckpt. Never raises."""
    try:
        p = Path(path)
        if not p.exists():
            return False, ("There is no file at %s — nothing changed."
                           % path)
        if not p.is_file():
            return False, ("%s is not a file — nothing changed." % path)
        if p.suffix.lower() not in SINGLE_FILE_SUFFIXES:
            return False, ("%s is not a picture model file — a "
                           "single-file checkpoint ends .safetensors "
                           "or .ckpt. Nothing changed." % path)
        return True, ""
    except Exception as e:
        return False, ("That file could not be checked (%s) — nothing "
                       "changed." % e.__class__.__name__)


def _single_file_info(path, base_key=None):
    """The variant-shaped info dict for a single-file
    checkpoint: the same keys as a folder entry (name,
    plain_name, repo, size_approx_bytes, steps, guidance,
    default_size, min_ram_gb, license), with "form" set to
    "single file" and the file itself as the one file.

    ``path`` is the checkpoint path (or its filename, for a
    known variant's own file); ``base_key`` pins the variant
    when the caller already knows it. When the filename matches
    a known variant's single file, that variant's steps,
    guidance, size and licence are used. An unknown file gets
    safe general defaults and never pretends to be a one-step
    turbo model — "xl" in the name means the bigger picture
    size and RAM floor, which is a guess about the file, not a
    fact. Never raises."""
    try:
        name = Path(path).name
        base = None
        if base_key is not None:
            base = VARIANTS.get(base_key)
        if base is None:
            for key, info in VARIANTS.items():
                sf = info.get("single_file") or {}
                if sf.get("file") == name:
                    base = info
                    base_key = key
                    break
        if base is not None:
            sf = base.get("single_file") or {}
            info = dict(base)
            info["form"] = "single file"
            info["name"] = base["name"] + " (single file)"
            info["plain_name"] = base["plain_name"] + " (single file)"
            info["label"] = base["label"] + " — single file"
            info["dir"] = name
            info["files"] = [name]
            info["size_approx_bytes"] = (sf.get("bytes")
                                         or base["size_approx_bytes"])
            info["single_file"] = sf
            return info
        is_xl = "xl" in name.lower()
        size = 0
        try:
            size = Path(path).stat().st_size
        except Exception:
            size = 0
        return {"name": name + " (single file)",
                "plain_name": name + " (single file)",
                "label": name + " (a file you picked)",
                "repo": "single file",
                "dir": name,
                "files": [name],
                "size_approx_bytes": size,
                "steps": 25, "guidance": 7.5,
                "default_size": 1024 if is_xl else 512,
                "min_ram_gb": 16 if is_xl else 8,
                "license": ("unknown — a file you picked yourself; "
                            "check the model's own licence before "
                            "sharing anything made with it."),
                "form": "single file",
                "single_file": {"file": name, "bytes": size,
                                "url": "", "sha256": None}}
    except Exception:
        return dict(VARIANTS[DEFAULT_VARIANT])


def _single_file_info_for_key(single_key):
    """The info dict for a variant's single-file pick key
    ("sd-turbo-single"). Never raises."""
    base_key = single_key[:-len(SINGLE_FILE_SUFFIX)]
    base = VARIANTS.get(base_key) or VARIANTS[DEFAULT_VARIANT]
    sf = base.get("single_file") or {}
    return _single_file_info(sf.get("file", base["dir"]),
                             base_key=base_key)


def variant_for_pick(pick):
    """The variant dict for a pick, or None.

    "" and "auto" mean the default variant; anything else must
    be an exact variant key, a variant's single-file key
    ("sd-turbo-single", V33), or a valid single-file
    checkpoint path — a GGUF filename or any other model name
    is not a picture model and returns None. A single-file
    pick resolves to the same variant's info with "form" set
    to "single file" — one slot, one variant list."""
    if not pick or pick == "auto":
        return VARIANTS[DEFAULT_VARIANT]
    if is_single_file_key(pick):
        return _single_file_info_for_key(pick)
    if _is_single_file_pick(pick):
        ok, _err = validate_browsed_file(pick)
        if ok:
            return _single_file_info(pick)
        return None
    return VARIANTS.get(pick)


# --- Browsed folders (V19) -------------------------------------------
# A picture model can also be a folder anywhere on the PC (the
# Browse… button), not just one of the five variants in
# models/. The stored pick is then the full folder path. The
# folder must look like a complete diffusers model folder:
# model_index.json plus the unet, text encoder, and VAE
# weights, plus the second text encoder when it is an XL
# folder (a folder with a text_encoder_2 directory is treated
# as XL and its second encoder is required too).

PICTURE_BROWSED_REQUIRED = [
    "model_index.json",
    "scheduler/scheduler_config.json",
    "tokenizer/tokenizer_config.json",
    "unet/diffusion_pytorch_model.safetensors",
    "text_encoder/model.safetensors",
    "vae/diffusion_pytorch_model.safetensors",
]
PICTURE_BROWSED_XL_REQUIRED = [
    "text_encoder_2/model.safetensors",
    "tokenizer_2/tokenizer_config.json",
]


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
    """(ok, files, error) for a browsed picture folder: it must
    be a folder with the diffusers files above. files is the
    exact file list the runner checks at load time. Never
    raises."""
    try:
        d = Path(path)
        if not d.exists():
            return False, [], ("There is no folder at %s — nothing "
                               "changed." % path)
        if not d.is_dir():
            return False, [], ("%s is not a folder — nothing "
                              "changed." % path)
        required = list(PICTURE_BROWSED_REQUIRED)
        if ((d / "text_encoder_2").is_dir()
                or (d / "tokenizer_2").is_dir()):
            required += PICTURE_BROWSED_XL_REQUIRED
        missing = [f for f in required if not (d / f).is_file()]
        if missing:
            return False, [], ("That folder is missing %s — it does "
                               "not look like a picture model folder."
                               % ", ".join(missing))
        return True, required, ""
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
    refusal. Steps and guidance are the safe general
    defaults (25 steps, 7.5) — a browsed folder does not say
    whether it is a one-step turbo model, so it is never
    assumed to be one. The picture size follows the model
    class named in model_index.json: 1024 for XL, 512
    otherwise. The licence is not known from the folder — the
    note says so. Never raises."""
    try:
        size = dir_size_bytes(path)
        need = size / 1024 ** 3 + 0.5 + 2.0
        _ok, files, _err = validate_browsed_dir(path)
        is_xl = False
        try:
            index = json.loads(
                (Path(path) / "model_index.json").read_text())
            is_xl = "XL" in str(index.get("_class_name", ""))
        except Exception:
            is_xl = False
        return {"name": Path(path).name + " (browsed folder)",
                "label": Path(path).name + " (a folder you picked)",
                "repo": "browsed folder",
                "dir": Path(path).name,
                "files": files,
                "size_approx_bytes": size,
                "min_ram_gb": max(8, math.ceil(need)),
                "steps": 25, "guidance": 7.5,
                "default_size": 1024 if is_xl else 512,
                "license": ("unknown — a folder you picked "
                            "yourself; check the model's own "
                            "licence before sharing anything made "
                            "with it.")}
    except Exception:
        return dict(VARIANTS[DEFAULT_VARIANT])


def _stored_picture_pick():
    """The stored picture pick from self/model_picks.json, or "".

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
    pick = data.get("picture")
    return pick if isinstance(pick, str) else ""


def resolve_variant(variant=None, model_dir=None):
    """Resolve which picture model to use.

    Order: an explicit variant key, the stored pick, the basename
    of the model dir, then the default. A variant key, a
    single-file key ("sd-turbo-single", V33), a browsed
    single-file checkpoint path, and a browsed folder all
    resolve through this one path — one slot, one loader.
    Returns (key, variant dict, note) — the note names a stored
    pick that was not a known variant, so the runner can say
    plainly it fell back to the default instead of failing
    silently.
    """
    note = ""
    if variant:
        if is_single_file_key(variant):
            return variant, _single_file_info_for_key(variant), note
        if _is_single_file_pick(variant):
            ok, err = validate_browsed_file(variant)
            if ok:
                return variant, _single_file_info(variant), note
            note = ("That picture file %s is not a picture model "
                    "file (%s) — using SD 1.5 instead."
                    % (variant, err))
            return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
        if _is_browsed_pick(variant):
            ok, _files, err = validate_browsed_dir(variant)
            if ok:
                return variant, _browsed_info(variant), note
            note = ("That picture folder %s is not a complete "
                    "picture model folder (%s) — using SD 1.5 "
                    "instead." % (variant, err))
            return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
        info = VARIANTS.get(variant)
        if info is None:
            note = ("Your picture pick %r is not a picture model I "
                    "know — using SD 1.5 instead." % variant)
            return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
        return variant, info, note
    stored = _stored_picture_pick()
    if stored:
        if is_single_file_key(stored):
            return stored, _single_file_info_for_key(stored), note
        if _is_single_file_pick(stored):
            ok, err = validate_browsed_file(stored)
            if ok:
                return stored, _single_file_info(stored), note
            if not Path(stored).exists():
                note = ("Your picture pick %s is not there any more "
                        "— using SD 1.5 instead." % stored)
            else:
                note = ("Your picture pick %s is not a picture "
                        "model file (%s) — using SD 1.5 instead."
                        % (stored, err))
            return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
        if _is_browsed_pick(stored):
            ok, _files, err = validate_browsed_dir(stored)
            if ok:
                return stored, _browsed_info(stored), note
            if not Path(stored).exists():
                note = ("Your picture pick %s is not there any more "
                        "— using SD 1.5 instead." % stored)
            else:
                note = ("Your picture pick %s is not a complete "
                        "picture model folder (%s) — using SD 1.5 "
                        "instead." % (stored, err))
            return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
        info = VARIANTS.get(stored)
        if info is not None:
            return stored, info, note
        note = ("Your picture pick %r is not a picture model I know "
                "— using SD 1.5 instead." % stored)
        return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note
    if model_dir is not None:
        p = Path(model_dir)
        if p.is_file() and _is_single_file_pick(str(model_dir)):
            return str(model_dir), _single_file_info(str(model_dir)), note
        for key, info in VARIANTS.items():
            if info["dir"] == p.name:
                return key, info, note
    return DEFAULT_VARIANT, VARIANTS[DEFAULT_VARIANT], note


def default_model_dir(models_dir=None, variant=None):
    """The default model dir for a variant.

    With no variant given, the stored pick decides (or the
    default when nothing is picked). The dir name follows the
    variant, so a picked model never collides with the default's
    folder. A single-file pick's default location is
    models/<the file>; a browsed file path is its own location.
    """
    if variant is None:
        variant = _stored_picture_pick() or DEFAULT_VARIANT
    if _is_single_file_pick(variant):
        return Path(variant)
    if is_single_file_key(variant):
        base_key = variant[:-len(SINGLE_FILE_SUFFIX)]
        info = VARIANTS.get(base_key) or VARIANTS[DEFAULT_VARIANT]
        sf = info.get("single_file") or {}
        base = Path(models_dir) if models_dir is not None else BASE / "models"
        return base / sf.get("file", info["dir"])
    if _is_browsed_pick(variant):
        return Path(variant)
    info = VARIANTS.get(variant) or VARIANTS[DEFAULT_VARIANT]
    base = Path(models_dir) if models_dir is not None else BASE / "models"
    return base / info["dir"]

# Estimated resident RAM when loaded: weights plus runtime
# overhead. An ESTIMATE, not a measurement — the file size is the
# published approximate, the overhead is the same 0.5 GB the
# brain router allows per loaded model.
ESTIMATED_RESIDENT_GB = round(
    MODEL_SIZE_APPROX_BYTES / 1024 ** 3 + 0.5, 2)

EXPLAIN = ("Pictures are made on this PC, offline, by a downloaded "
           "picture model (SD 1.5 — 20-25 steps, minutes a picture "
           "on CPU, about 512x512). "
           "It needs a modern PC with at least 8 GB of RAM and AVX2, "
           "plus the model downloaded first — as a folder or as one "
           "single file. On an old PC like the Lenovo T430 it cannot "
           "run, and this slot says so instead of pretending. No "
           "picture is ever made up: if no model is loaded, no "
           "picture is produced.")


def model_files_present(model_dir, files=None):
    """True only when the picture model looks complete. A folder
    counts when the index plus the weight files are all there —
    a half-downloaded folder counts as missing, never as
    loadable. A single-file checkpoint (V33) counts when the
    file itself is there. `files` defaults to the default
    variant's files; a picked variant checks its own list."""
    d = Path(model_dir)
    if d.is_file():
        return d.suffix.lower() in SINGLE_FILE_SUFFIXES
    return all((d / f).exists() for f in (MODEL_FILES if files is None
                                          else files))


def _safetensors_whole(path):
    """True when a .safetensors file's header parses and every
    tensor it declares fits inside the file — a download cut
    short fails this, where presence alone passed it. The
    format is 8 little-endian bytes of header length, a JSON
    header, then the tensor data; each entry's data_offsets
    are relative to the start of the data section. A header
    that is absurdly large, unparseable, or declares data
    past the end of the file reads as truncated. Never raises."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
            if len(head) < 8:
                return False
            (n,) = struct.unpack("<Q", head)
            if n <= 0 or n > 100 * 1024 * 1024:
                return False
            raw = fh.read(n)
            if len(raw) < n:
                return False
            header = json.loads(raw.decode("utf-8"))
            if not isinstance(header, dict):
                return False
            header.pop("__metadata__", None)
            size = os.path.getsize(path)
            for entry in header.values():
                if not isinstance(entry, dict):
                    return False
                offsets = entry.get("data_offsets")
                if (not isinstance(offsets, (list, tuple))
                        or len(offsets) != 2):
                    return False
                if offsets[1] > size - 8 - n:
                    return False
            return True
    except Exception:
        return False


def model_files_whole(model_dir, files=None, sizes=None,
                      expected_bytes=None):
    """True when the model on disk looks WHOLE, not just
    present — the gate that stops a truncated download from
    reaching the loader (Nov 24: a 4.3 GB folder with a file
    cut short passed the presence gate and detonated at load
    with a meta-tensor error). A folder counts when every
    listed file exists, every .safetensors weight file parses
    its header with all declared tensor data inside the file,
    and — when ``sizes`` names a file — it is exactly that
    many bytes (FOLDER_WEIGHT_SIZES, verified live against
    the repos). A single-file checkpoint counts when it is a
    known suffix, parses as safetensors (a .ckpt counts on
    presence alone), and — when ``expected_bytes`` is given —
    is exactly that many bytes. Never raises."""
    d = Path(model_dir)
    if d.is_file():
        if d.suffix.lower() not in SINGLE_FILE_SUFFIXES:
            return False
        if (expected_bytes is not None
                and d.stat().st_size != expected_bytes):
            return False
        if d.suffix.lower() == ".safetensors":
            return _safetensors_whole(d)
        return True
    names = MODEL_FILES if files is None else files
    sizes = sizes or {}
    for f in names:
        p = d / f
        if not p.is_file():
            return False
        if f in sizes and p.stat().st_size != sizes[f]:
            return False
        if (p.suffix.lower() == ".safetensors"
                and not _safetensors_whole(p)):
            return False
    return True


def _read_switches(switches_path=None):
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


# Single-file loads need the SPECIFIC pipeline class for the
# model's family (V36, Nov 18 — corrected). Only the specific
# classes have from_single_file (FromSingleFileMixin):
# AutoPipelineForText2Image does NOT have it (it inherits
# only ConfigMixin) and neither does the base DiffusionPipeline
# — verified against real diffusers 0.43.0. The first fix
# (fall back to DiffusionPipeline) was wrong on both counts
# and is superseded here: SDXL models (SDXL Turbo/base,
# SSD-1B) load with StableDiffusionXLPipeline, SD 1.5 models
# (SD Turbo, SD 1.5) with StableDiffusionPipeline. The variant
# carries its family; a browsed file whose family the variant
# gets wrong falls back to the other class once, so it still
# loads instead of failing on a wrong guess.
_PIPELINE_CLASS_FOR_FAMILY = {
    "sdxl": "StableDiffusionXLPipeline",
    "sd15": "StableDiffusionPipeline",
}


def _pipeline_classes_for_variant(variant_key):
    """(primary, fallback) diffusers pipeline class names for a
    variant: its own family's class first, the other family's
    class second. Unknown variant -> SD 1.5 first (the
    default). Never raises."""
    try:
        family = (VARIANTS.get(variant_key) or {}).get("family")
    except Exception:
        family = None
    primary = _PIPELINE_CLASS_FOR_FAMILY.get(family)
    if primary is None:
        primary = "StableDiffusionPipeline"
    fallback = ("StableDiffusionPipeline"
                if primary == "StableDiffusionXLPipeline"
                else "StableDiffusionXLPipeline")
    return primary, fallback


# Single-file loads need the pipeline's own config files
# (V36, Nov 18): from_single_file reads the config for the
# pipeline's components (scheduler, tokenizers, VAE...) — with
# no config= it fetches them from the hub, which hung behind
# the sandbox proxy (proof1) and failed outright offline
# (proof2, LocalEntryNotFoundError). The configs are bundled
# in the zip (models/picture-configs/<family>/, 3.1 MB SDXL +
# 1.6 MB SD 1.5), so a single-file load never touches the
# network. A missing bundled config falls back to no config=
# (the hub fetch) instead of failing.
_PICTURE_CONFIG_FOR_CLASS = {
    "StableDiffusionXLPipeline": "sdxl",
    "StableDiffusionPipeline": "sd15",
}


def _picture_config_dir(class_name):
    """The bundled local config dir for a pipeline class, or
    None when it is not there (the caller then lets diffusers
    fetch the config). The dir is picked by the class being
    tried, not the variant — the fallback class needs its own
    family's config. Never raises."""
    try:
        family = _PICTURE_CONFIG_FOR_CLASS.get(class_name)
        if not family:
            return None
        d = BASE / "models" / "picture-configs" / family
        if (d / "model_index.json").is_file():
            return d
        return None
    except Exception:
        return None


def _real_pipeline_factory(model_dir, variant_key=None):
    """The production factory: diffusers, local files only, on
    the graphics card when one is usable, CPU otherwise.

    One factory, one loader: a single-file checkpoint
    (.safetensors/.ckpt) loads with from_single_file, a folder
    loads with from_pretrained — the form is decided by the
    path, not by a second code path. Both forms use the
    SPECIFIC pipeline class for the variant's family (see
    above): the Auto class has no from_single_file, so a
    single-file load through it raised AttributeError and no
    picture could load at all (a real tester hit this, V33).
    ``variant_key`` is the runner's picked variant; the
    injected test factories take one argument, so the runner
    only passes the variant to the production factory."""
    import torch
    from diffusers import (StableDiffusionPipeline,
                           StableDiffusionXLPipeline)
    # The diffusers import creates transformers' log handlers —
    # the torchvision-warning filter must be re-attached to them
    # now (see silence_torchvision_warnings: the module-top call
    # ran before the handlers existed).
    from tools.gen_slots import silence_torchvision_warnings
    silence_torchvision_warnings()
    classes = {"StableDiffusionPipeline": StableDiffusionPipeline,
               "StableDiffusionXLPipeline": StableDiffusionXLPipeline}
    primary_name, fallback_name = _pipeline_classes_for_variant(
        variant_key)
    path = Path(model_dir)
    single = path.is_file() and path.suffix.lower() in SINGLE_FILE_SUFFIXES
    last_error = None
    # Deep-test (V37): the dtype follows the DEVICE, not the
    # variant. On a graphics card it is fp16 (native, fast).
    # On the CPU it is fp32 — fp16 has no native support on
    # x86, and PyTorch emulates it so slowly the VAE decode
    # takes 176x longer (measured live: a 64x64 decode 282s
    # in fp16 vs 1.6s in fp32; a 256x256 decode never finished
    # in fp16 and the process died). The old V36 comment
    # (fp16 because SDXL in fp32 is ~9 GB) is superseded: an
    # SDXL that never finishes is worse than one that needs
    # RAM, and the SD 1.5 default is ~3.4 GB in fp32.
    # _picture_device never raises.
    _device, _low_vram = _picture_device()
    _dtype = torch.float32 if _device == "cpu" else torch.float16
    for name in (primary_name, fallback_name):
        cls = classes[name]
        try:
            if single:
                kwargs = {"torch_dtype": _dtype,
                          "local_files_only": True,
                          # Never the meta path (V36, Nov 18):
                          # diffusers 0.43.0 from_single_file
                          # with low_cpu_mem_usage=True raises
                          # NameError when accelerate is absent
                          # (single_file_model.py:497 — the
                          # import lives behind an
                          # is_accelerate_available() guard)
                          # and crashes at dispatch_model on a
                          # meta tensor when it is present
                          # (proof4). The non-meta load
                          # (load_state_dict, strict=False)
                          # cannot hit either. Passed explicitly
                          # so the behaviour is identical
                          # whether or not accelerate happens
                          # to be installed on the machine.
                          "low_cpu_mem_usage": False}
                cfg = _picture_config_dir(name)
                if cfg is not None:
                    kwargs["config"] = str(cfg)
                pipe = cls.from_single_file(str(path), **kwargs)
            else:
                # Never the meta path (same V36 fix as the
                # single-file branch above, Nov 24): diffusers
                # 0.43.0 defaults low_cpu_mem_usage to True, so
                # the model is built under init_empty_weights
                # (meta device) and any weight missing from the
                # folder stays a meta tensor — pipe.to() below
                # then raises "Cannot copy out of meta tensor"
                # instead of a plain load error (a tester hit
                # exactly this). The trade is peak RAM: a folder
                # load without the low-memory path peaks ~6 GB
                # (V37 comment, lines 125-130), the same as the
                # single-file branch already pays — and the
                # wholeness gate in status() now refuses a
                # truncated folder before the load is attempted,
                # so a bad folder fails fast with plain words
                # instead of burning the RAM and then crashing.
                pipe = cls.from_pretrained(
                    str(model_dir), torch_dtype=_dtype,
                    local_files_only=True,
                    low_cpu_mem_usage=False)
            # V37 (Nov 19, GPU fix): run on the graphics card
            # when this machine has one and the installed torch
            # can see it (torch.cuda.is_available()) — before
            # this the pipeline always went to the CPU, so the
            # GPU sat idle while the CPU and RAM did all the
            # work and the PC could freeze. On a machine with
            # no usable GPU this is exactly "cpu", as before.
            # _device was read before the load (it also picks
            # the dtype above); it is reused here, not re-read.
            pipe = pipe.to(_device)
            # V37 (Nov 19): slice the attention and the VAE
            # once the pipeline is loaded — both cut peak
            # inference memory (the folder-form load peaked
            # ~6 GB without them). Each is guarded: slicing
            # is an optimisation, never a reason to fail a
            # load that worked.
            for _slicing in ("enable_attention_slicing",
                             "enable_vae_slicing"):
                try:
                    getattr(pipe, _slicing)()
                except Exception:
                    pass
            if _device == "cuda" and _low_vram:
                # V37 (Nov 19, GPU fix): a small card (under
                # 4 GB of VRAM — a 2 GB card, like the friend's)
                # cannot hold the whole model at once, so the
                # parts not being used wait on the CPU and swap
                # onto the card as needed. Slower than keeping
                # it all on the card, but it runs instead of
                # dying out of memory. Only on small cards: a
                # big card keeps everything on it, where it is
                # fastest. Guarded twice — model offload first,
                # sequential (layer-by-layer, slowest but
                # smallest) if that is refused — and if both
                # are refused the sliced pipeline still runs,
                # as before.
                for _offload in ("enable_model_cpu_offload",
                                 "enable_sequential_cpu_offload"):
                    try:
                        getattr(pipe, _offload)()
                        break
                    except Exception:
                        continue
            return pipe
        except Exception as exc:  # noqa: BLE001 - fallback, then report
            last_error = exc
    raise last_error


# -- picture libraries: automatic install (V36, Nov 18) --------
# The installer never installed them — install.py had no mention
# of torch or diffusers at all — so a fresh install could never
# draw a picture unless the person ran a pip command by hand.
# And torchvision was missing too, which transformers only warns
# about (three console warnings, PIL fallback). Now the libraries
# install themselves, on the first picture request, in the
# background: torch + torchvision (CUDA when the machine has
# a compatible NVIDIA card, CPU otherwise — matching versions)
# + diffusers + transformers + accelerate, newest versions that
# work with their Python. Never just a pip command, never a
# question. The install is verified by real imports after — pip
# saying so is not proof.
PICTURE_TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
# V37 (Nov 19, GPU fix): the CUDA index torch + torchvision
# come from when the machine has a compatible NVIDIA card
# (see detect_picture_gpu below). CUDA 12.6 — NOT cu121 and
# NOT cu130/cu132. cu121 is old: it only carries old torch
# releases, so a machine that should get the newest torch
# would get a years-old one instead. cu130/cu132 only carry
# wheels for newer cards (sm_75 and up — a GTX 1050 / 2 GB
# card is sm_61 and has no wheel there at all). cu126 carries
# torch 2.14.1, the same generation the CPU index resolves
# today, with wheels for sm_50 and up — so the old 2 GB cards
# this fix is for can actually use it — and it needs only a
# CUDA 12.6-capable driver (525+), not a brand-new one.
# Verified live: the cu126 index exists and lists torch,
# torchvision and the nvidia-cuda-runtime-cu12 packages
# (download.pytorch.org/whl/cu126, Nov 19). Wren pins no torch
# version, so pip resolves the newest torch on whichever index
# is used — the index is the whole choice.
PICTURE_TORCH_CUDA_INDEX = "https://download.pytorch.org/whl/cu126"
# V37 (Nov 19, GPU fix): below this much VRAM the pipeline
# gets CPU offload at load time (see _real_pipeline_factory).
# 4 GB: SD 1.5 in fp16 needs ~2 GB for the UNet alone, plus
# the text encoder and VAE — under 4 GB it does not all fit
# at once. At 4 GB and up everything stays on the card.
LOW_VRAM_GB = 4.0
# V36, Nov 18: diffusers is PINNED, not "latest". A tester on
# an older diffusers hit AttributeError (no from_single_file on
# the Auto class) and no picture could load. 0.43.0 is the
# version verified with this code (the real single-file load
# proof, pinned + newest — they are the same version today).
# The installer installs this exact version; a newer diffusers
# is only used if this pin is re-verified and moved on purpose.
# Note the correction that same day: upgrading did NOT fix the
# tester, and never could — no diffusers has from_single_file
# on the Auto class. The fix is the family-specific pipeline
# class in _real_pipeline_factory above; the pin only stops
# version drift on top of that.
PINNED_DIFFUSERS = "diffusers==0.43.0"
PICTURE_INSTALL_STATUS = BASE / "self" / "picture-libs-install.json"
_INSTALL_LOCK = threading.Lock()
_INSTALL_RUNNING = False

# V40.2 (Dec 1, picture fixes): one line per picture ask, to
# self/picture-decisions.log — which gate stopped it, the
# device actually used, and how long the owner waited. On a
# tester's PC that file alone answers "why did no picture
# come out" in a minute.
PICTURE_DECISION_LOG = BASE / "self" / "picture-decisions.log"
# The exact words for a picture stopped by the owner (Fix 4):
# handle_chat_turn returns this verbatim, never wrapped in
# "I could not draw that (...)".
_STOPPED_MESSAGE = "Stopped — no picture was made."
# The honest size of the picture-libraries download (Fix 2):
# the CUDA install is roughly 2-3 GB, the CPU install about
# 200 MB — the old message said "about 200 MB" for both.
_PICTURE_LIBRARY_SIZE = ("about 2-3 GB with a graphics card, "
                         "about 200 MB without")
# Generation progress (Fix 5): set while a picture is being
# made, cleared when it finishes — the GUI polls it and shows
# elapsed time instead of a bare "thinking".
_PICTURE_PROGRESS = {"active": False, "started": None, "prompt": ""}
_PICTURE_PROGRESS_LOCK = threading.Lock()
# The running picture worker (Fix 4): tracked so Stop can kill
# it — the timeout path already kills the process group, and
# Stop reuses exactly that. _STOP_REQUESTED is set only when a
# worker is actually running, and cleared at the start of the
# next generation, so a stale stop can never poison a later
# picture.
_CURRENT_WORKER = None
_CURRENT_WORKER_LOCK = threading.Lock()
_STOP_REQUESTED = False


def _log_picture_decision(prompt, outcome, device="", wait_s=None,
                          detail=""):
    """One line per picture ask, to self/picture-decisions.log:
    when, what was asked, which gate stopped it (switch /
    hardware / libraries / model / timeout / worker_error /
    stopped / no_prompt) or "success", the device actually used
    (cuda / cpu / "" when no generation ran), and how long the
    owner waited. One JSON object per line, so the file can be
    read by eye or by a script. Never raises."""
    try:
        line = {"at": time.strftime("%Y-%m-%d %H:%M:%S",
                                    time.localtime()),
                "prompt": (prompt or "")[:100],
                "outcome": outcome,
                "device": device or "",
                "wait_s": (round(float(wait_s), 1)
                           if wait_s is not None else None),
                "detail": (detail or "")[:200]}
        PICTURE_DECISION_LOG.parent.mkdir(parents=True, exist_ok=True)
        with PICTURE_DECISION_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
    except Exception:
        pass


def _gate_outcome_for_detail(detail):
    """Map a plain gate message to its decision-log outcome
    (switch / hardware / libraries / model / worker_error), by
    the words the gate itself uses. Only for the in-process
    load path, where the gate is known by its message alone.
    Never raises."""
    try:
        text = (detail or "").lower()
    except Exception:
        return "worker_error"
    if "switch is off" in text or "master switch is off" in text:
        return "switch"
    if "cannot run" in text:
        return "hardware"
    if "libraries" in text:
        return "libraries"
    if "model" in text:
        return "model"
    return "worker_error"


def _bytes_str(n):
    """Plain size words: 4.3 GB, 512 MB, 0 B. Never raises."""
    try:
        n = float(n)
    except Exception:
        return ""
    if n >= 1024 ** 3:
        return "%.1f GB" % (n / 1024 ** 3)
    if n >= 1024 ** 2:
        return "%d MB" % round(n / 1024 ** 2)
    if n >= 1024:
        return "%d KB" % round(n / 1024)
    return "%d B" % int(n)


def _install_time_str(at):
    """A status-file epoch as clock time (HH:MM), or "" when it
    cannot be read. Never raises."""
    try:
        return time.strftime("%H:%M", time.localtime(float(at)))
    except Exception:
        return ""


def _model_size_bytes(model_dir):
    """Bytes of a picture model on disk: a single file's own
    size, a folder's total, 0 when it is not there. Never
    raises."""
    try:
        d = Path(model_dir)
        if d.is_file():
            return d.stat().st_size
        if d.is_dir():
            return dir_size_bytes(d)
    except Exception:
        pass
    return 0


def picture_progress():
    """Whether a picture is being made right now, and for how
    long: {"active", "elapsed_s", "prompt"}. The GUI polls this
    and shows the elapsed time while a picture is being made.
    Never raises."""
    try:
        with _PICTURE_PROGRESS_LOCK:
            active = bool(_PICTURE_PROGRESS["active"])
            started = _PICTURE_PROGRESS["started"]
            prompt = _PICTURE_PROGRESS["prompt"]
        if not active or started is None:
            return {"active": False, "elapsed_s": 0.0, "prompt": ""}
        return {"active": True,
                "elapsed_s": max(0.0, time.monotonic() - started),
                "prompt": prompt}
    except Exception:
        return {"active": False, "elapsed_s": 0.0, "prompt": ""}


def _picture_progress_start(prompt):
    try:
        with _PICTURE_PROGRESS_LOCK:
            _PICTURE_PROGRESS["active"] = True
            _PICTURE_PROGRESS["started"] = time.monotonic()
            _PICTURE_PROGRESS["prompt"] = (prompt or "")[:100]
    except Exception:
        pass


def _picture_progress_stop():
    try:
        with _PICTURE_PROGRESS_LOCK:
            _PICTURE_PROGRESS["active"] = False
            _PICTURE_PROGRESS["started"] = None
            _PICTURE_PROGRESS["prompt"] = ""
    except Exception:
        pass


def request_picture_stop():
    """Stop a picture that is being made right now: kill the
    running worker's process group (the same kill the timeout
    path already uses) and mark the run stopped, so the turn
    answers "Stopped — no picture was made." instead of
    waiting for the worker to finish. Returns True when a
    worker was running and was killed, False when no picture
    was being made. Never raises."""
    global _STOP_REQUESTED
    try:
        with _CURRENT_WORKER_LOCK:
            proc = _CURRENT_WORKER
            if proc is not None:
                _STOP_REQUESTED = True
        if proc is not None:
            _kill_process_group(proc)
            return True
        return False
    except Exception:
        return False


def detect_picture_gpu(run=None):
    """Whether this machine has an NVIDIA graphics card pictures
    can run on. Returns {"has_gpu", "name", "vram_gb",
    "reason"}: has_gpu True only for a usable NVIDIA card
    (name + VRAM when they could be measured). ``run`` is a
    test hook for the probe commands; production passes none
    and the real machine is probed. Never raises and never
    touches the network: any failure — no nvidia-smi, no card,
    a card too old for CUDA, a probe error — reads as "no GPU,
    use CPU", with the plain reason why. ``reason`` is "" when
    a card was found, otherwise the plain words for the
    no-GPU message.

    The probe itself lives in tools/gpu.py (detect_gpu — the
    same probe the brain runner already uses and tests:
    nvidia-smi first for the exact name + VRAM + compute
    capability, WMIC/lspci fallbacks, and the age gate that
    refuses cards older than Maxwell / compute capability 5.0,
    which the CUDA torch wheels cannot load either). Only
    NVIDIA/CUDA counts here: torch's CUDA wheels run on
    NVIDIA cards only, so an AMD or Intel Arc card — usable
    for the brain runner's Vulkan build — is still "no GPU"
    for pictures, said plainly. If tools/gpu.py cannot be
    imported or its probe fails, a small nvidia-smi probe runs
    instead, so one broken import never takes pictures down
    with it."""
    try:
        from tools import gpu as _gpu
        info = _gpu.detect_gpu(run=run)
    except Exception:
        info = None
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total",
                 "--format=csv,noheader"],
                capture_output=True, text=True, timeout=10)
            if getattr(out, "returncode", 1) == 0:
                text = (getattr(out, "stdout", "") or "").strip()
                if text and "," in text:
                    _name, _mem = text.splitlines()[0].rsplit(",", 1)
                    _name = _name.strip()
                    try:
                        _mb = int(float(_mem.strip().lower()
                                        .replace("mib", "").strip()))
                    except Exception:
                        _mb = None
                    if _name:
                        info = {"found": True, "usable": True,
                                "name": _name, "vendor": "nvidia",
                                "backend": "cuda", "vram_mb": _mb,
                                "vram_gb": (round(_mb / 1024.0, 2)
                                            if _mb is not None else None),
                                "how": "nvidia-smi", "reason": "",
                                "note": ""}
        except Exception:
            info = None
    try:
        if not info or not info.get("found") or not info.get("usable"):
            reason = ""
            if isinstance(info, dict):
                reason = info.get("reason") or ""
            if not reason:
                reason = ("No compatible graphics card was found — "
                          "pictures run on the CPU and will be slower.")
            return {"has_gpu": False, "name": None, "vram_gb": None,
                    "reason": reason}
        if info.get("vendor") != "nvidia" or info.get("backend") != "cuda":
            return {"has_gpu": False, "name": info.get("name"),
                    "vram_gb": info.get("vram_gb"),
                    "reason": ("The graphics card in this PC (%s) is not "
                               "an NVIDIA card, and the picture libraries "
                               "only run on the graphics card with NVIDIA "
                               "cards — so pictures run on the CPU and will "
                               "be slower."
                               % (info.get("name") or "unknown"))}
        return {"has_gpu": True, "name": info.get("name"),
                "vram_gb": info.get("vram_gb"), "reason": ""}
    except Exception:
        return {"has_gpu": False, "name": None, "vram_gb": None,
                "reason": ("The graphics card could not be checked — "
                           "pictures run on the CPU and will be slower.")}


def _picture_device():
    """("cuda"/"cpu", low_vram): where the pipeline runs.
    "cuda" only when torch is installed AND torch.cuda
    says a card is really there — the install-time detection
    is not trusted on its own (a driver update, a card
    removed, a CUDA torch that cannot see the card all read
    as CPU here, and the picture still gets made). low_vram
    is True when the card has under LOW_VRAM_GB of VRAM, or
    when the VRAM could not be measured (unknown reads as
    small — the safe side). Never raises; anything at all
    wrong reads as ("cpu", False)."""
    try:
        import torch
        if torch.cuda.is_available():
            try:
                total = torch.cuda.get_device_properties(0).total_memory
                vram_gb = total / (1024.0 ** 3)
            except Exception:
                vram_gb = None
            low = vram_gb is None or vram_gb < LOW_VRAM_GB
            return "cuda", low
    except Exception:
        pass
    return "cpu", False


def _picture_venv_command(py, torch_index=None):
    """The commands that install the set by hand — the venv
    Python (never bare ``pip install``: Wren runs from its own
    .venv, so a bare pip command lands in the system Python and
    Wren still cannot see it), torch + torchvision from the
    given PyTorch index (the CUDA index when the machine has a
    compatible NVIDIA card, the CPU index otherwise — the
    default is CPU, as before; the default index would pull
    the huge CUDA build) and diffusers + transformers +
    accelerate from PyPI. TWO commands, not one: mixing the
    CPU index and PyPI in a single pip call lets pip pick a
    mismatched torch / torchvision pair (torch 2.15.0+cpu with
    torchvision 0.29.2 from PyPI — torchvision then fails to
    import, "operator torchvision::nms does not exist" —
    proven in a scratch venv Nov 18). One index per call,
    exactly like install_picture_libraries does, so each pair
    resolves against its own index. accelerate rides with the
    PyPI call (V37, Nov 19): without it diffusers cannot use
    its low-memory load path and a folder-form load peaks
    ~6 GB."""
    index = torch_index or PICTURE_TORCH_INDEX
    return (f"{py} -m pip install --index-url "
            f"{index} torch torchvision\n"
            f"{py} -m pip install {PINNED_DIFFUSERS} transformers "
            f"accelerate")


def _picture_imports_missing(py, run):
    """The picture libraries that cannot be imported under ``py``,
    one probe each — only run when the whole-set check just
    failed, so the plain message can name the culprits. ``run``
    is the same hook the install uses. Never raises."""
    missing = []
    for module in REQUIRED_LIBRARIES:
        try:
            r = run([str(py), "-c", "import %s" % module],
                    cwd=BASE, capture_output=True)
            if getattr(r, "returncode", 1) != 0:
                missing.append(module)
        except Exception:
            missing.append(module)
    return missing


def install_picture_libraries(py=None, run=None, gpu_info=None):
    """Install the picture libraries automatically. torch +
    torchvision come from the PyTorch CUDA index when the
    machine has a compatible NVIDIA card (detect_picture_gpu),
    and from the PyTorch CPU index otherwise (the default
    index would pull the huge CUDA build on a machine with no
    card, and the CPU index would waste a card that is there).
    diffusers + transformers + accelerate come from PyPI, one
    pip call each so the resolver picks matching versions
    (torchvision pins its torch). Verifies the imports after.
    When the CUDA install fails, it falls back to CPU torch
    rather than leaving the app with no pictures at all, and
    says so plainly. Returns (ok, detail): ok True when all
    five import, else False with a plain message and the exact
    venv command to run. ``py`` defaults to this Python (the
    venv Wren runs under); ``run`` is the test hook for the pip
    calls (detection always probes the real machine);
    ``gpu_info`` is a test hook for the detection result
    (a detect_picture_gpu dict — production passes none and
    the machine is probed). Never raises."""
    run = run or subprocess.run
    py = str(py or sys.executable)
    if gpu_info is None:
        gpu_info = detect_picture_gpu()
    use_cuda = bool((gpu_info or {}).get("has_gpu"))
    torch_index = (PICTURE_TORCH_CUDA_INDEX if use_cuda
                   else PICTURE_TORCH_INDEX)
    gpu_name = (gpu_info or {}).get("name")
    if use_cuda:
        installed_note = ("Picture libraries installed — pictures run "
                          "on the graphics card%s."
                          % (" (%s)" % gpu_name if gpu_name else ""))
    else:
        installed_note = ("Picture libraries installed — %s"
                          % ((gpu_info or {}).get("reason") or
                             "no compatible graphics card was found, so "
                             "pictures run on the CPU and will be slower."))

    def _install_once(index):
        """One torch round + one PyPI round + the import probe.
        Returns True only when the imports really work — pip
        saying so is not proof. Never raises."""
        run([py, "-m", "pip", "install", "--index-url",
             index, "torch", "torchvision"],
            cwd=BASE)
        run([py, "-m", "pip", "install", PINNED_DIFFUSERS,
             "transformers", "accelerate"], cwd=BASE)
        try:
            r = run([py, "-c",
                     "import torch, torchvision, diffusers, "
                     "transformers, accelerate, huggingface_hub"],
                    cwd=BASE,
                    capture_output=True)
            return getattr(r, "returncode", 1) == 0
        except Exception:
            return False

    try:
        # V36, Nov 18 (installer guarantee): one failed pip
        # call is retried once before the install is declared
        # failed — a transient network blip must not leave the
        # app without pictures.
        for _attempt in (1, 2):
            if _install_once(torch_index):
                return True, installed_note
        if use_cuda:
            # V37 (Nov 19, GPU fix): the graphics-card install
            # failed twice — fall back to CPU torch instead of
            # leaving the app with no pictures. CPU pictures
            # are slow, but they work; the plain note says
            # what happened and what to try (an NVIDIA driver
            # update) so the card can be used next time.
            if _install_once(PICTURE_TORCH_INDEX):
                return True, ("The graphics-card (CUDA) picture "
                              "libraries could not be installed, so "
                              "Wren fell back to the CPU version — "
                              "pictures can run, but they will be "
                              "slower than on the graphics card. If "
                              "the graphics card should have worked, "
                              "update the NVIDIA driver and try again.")
        missing = _picture_imports_missing(py, run)
        if use_cuda:
            fail_head = ("The picture libraries could not be "
                         "installed — neither the graphics-card "
                         "(CUDA) version nor the CPU fallback "
                         "worked%s — pictures stay off. Try again "
                         "later with the CPU version by hand:\n  %s"
                         % (" (still missing: %s)"
                            % ", ".join(missing) if missing else "",
                            _picture_venv_command(py)))
        else:
            fail_head = ("The picture libraries could not be "
                         "installed%s — pictures stay off. Try again "
                         "later with:\n  %s"
                         % (" (still missing: %s)"
                            % ", ".join(missing) if missing else "",
                            _picture_venv_command(py)))
        return False, fail_head
    except Exception as exc:
        return False, ("The picture libraries could not be "
                       "installed (%s) — pictures stay off. Try "
                       "again later with:\n  %s"
                       % (exc.__class__.__name__,
                          _picture_venv_command(py)))


def _read_picture_install_status():
    try:
        data = json.loads(
            PICTURE_INSTALL_STATUS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_picture_install_status(status, detail):
    try:
        PICTURE_INSTALL_STATUS.parent.mkdir(parents=True,
                                            exist_ok=True)
        PICTURE_INSTALL_STATUS.write_text(
            json.dumps({"status": status, "at": time.time(),
                        "detail": detail}),
            encoding="utf-8")
    except Exception:
        pass


def _install_picture_libraries_background():
    """The background install worker: installs, records the
    outcome, and clears any cached load refusal on the picture
    slot so the next request re-checks instead of repeating
    the old error. Runs in a daemon thread; never raises."""
    global _INSTALL_RUNNING
    try:
        ok, detail = install_picture_libraries()
        _write_picture_install_status("done" if ok else "failed",
                                      detail)
    except Exception as exc:
        _write_picture_install_status(
            "failed",
            "The picture libraries could not be installed "
            "(%s) — pictures stay off." % exc.__class__.__name__)
    finally:
        with _INSTALL_LOCK:
            _INSTALL_RUNNING = False
        try:
            inst = _instance
            if inst is not None:
                inst.release()
        except Exception:
            pass


def picture_libraries_state(start=False):
    """The picture-libraries state when they are missing.
    With start=False (the default) it only REPORTS — it never
    starts a download, so the Models screen and any status
    probe can call it freely. With start=True (a real picture
    request) it also starts the automatic install in the
    background, once. Returns (state, detail): "ready" when
    the libraries are now present (a finished background
    install), "installing" while the download runs,
    "missing_library" when the last attempt failed recently
    and should not be retried yet, or when nothing has been
    attempted yet (with a plain note that they download
    automatically on the first picture request). Never raises;
    never blocks — the download runs in a daemon thread."""
    global _INSTALL_RUNNING
    if not missing_libraries(*REQUIRED_LIBRARIES):
        return "ready", ""
    with _INSTALL_LOCK:
        if _INSTALL_RUNNING:
            return ("installing",
                    "The picture libraries are still downloading "
                    "(torch, torchvision, diffusers, transformers "
                    "and accelerate — " + _PICTURE_LIBRARY_SIZE +
                    ", a big download, a few minutes on a fast "
                    "connection). Ask me again when it is done and "
                    "I will draw the picture.")
        st = _read_picture_install_status()
        try:
            age = time.time() - float(st.get("at") or 0)
        except Exception:
            age = 1e9
        if st.get("status") == "failed" and age < 3600:
            return "missing_library", (
                st.get("detail")
                or "The picture libraries could not be installed.")
        if st.get("status") == "installing" and age < 1800:
            # V40.2 (Dec 1, picture fixes): "installing" with no
            # install thread running in this process is STALE —
            # the app was closed mid-install and the daemon
            # thread died with it, so nothing is downloading at
            # all. The top of this function already returned
            # when _INSTALL_RUNNING is True, so reaching here
            # means the install is dead. Never report the stale
            # state: restart the install on a real picture ask,
            # or say it stopped (a report-only probe never
            # starts a download).
            if not start:
                return ("missing_library",
                        "The picture libraries install stopped — "
                        "the app was closed while it was "
                        "downloading. It will start again when you "
                        "next ask for a picture.")
            _INSTALL_RUNNING = True
            _write_picture_install_status("installing", "downloading")
            threading.Thread(
                target=_install_picture_libraries_background,
                daemon=True).start()
            return ("installing",
                    "The earlier picture-libraries install stopped "
                    "when the app was closed — starting it again "
                    "now (torch, torchvision, diffusers, "
                    "transformers and accelerate, " +
                    _PICTURE_LIBRARY_SIZE + "). Ask me again when "
                    "it is done and I will draw the picture.")
        if not start:
            return ("missing_library",
                    "The picture libraries are not installed yet "
                    "(torch, torchvision, diffusers, transformers "
                    "and accelerate) — they download automatically "
                    "the first time you ask for a picture (" +
                    _PICTURE_LIBRARY_SIZE + ", a few minutes on a "
                    "fast connection, longer on a slow one). No "
                    "need to install anything by hand.")
        _INSTALL_RUNNING = True
        _write_picture_install_status("installing", "downloading")
        threading.Thread(
            target=_install_picture_libraries_background,
            daemon=True).start()
        return ("installing",
                "The picture libraries are not installed yet — I "
                "am downloading them now (torch, torchvision, "
                "diffusers, transformers and accelerate, " +
                _PICTURE_LIBRARY_SIZE + " — a few minutes on a "
                "fast connection, longer on a slow one). Ask me "
                "again when it is done and I will draw the "
                "picture.")


def _weight_mismatch_message(exc, model_dir, variant):
    """Plain mismatch error, or None when this is not one.

    V37 (Nov 19): when a checkpoint's weights do not match the
    picked variant's architecture, diffusers fails the load
    with a size mismatch / state_dict key error. That must be
    said plainly, naming the file and the variant, so the owner
    knows to re-download the right file — never the diffusers
    flag that fills mismatched weights with random values
    instead of failing, which would draw wrong pictures
    silently. Never raises."""
    try:
        text = str(exc).lower()
    except Exception:
        return None
    name = (variant or {}).get("name") or "the picked picture model"
    if "meta tensor" in text:
        # Nov 24: a weight that never left the meta device means
        # the model folder is incomplete or damaged (a download
        # cut short, or a folder assembled from mismatched
        # parts) — the torch traceback says nothing about that,
        # so say it plainly, with where to get the whole model.
        repo = (variant or {}).get("repo") or ""
        link = ("https://huggingface.co/%s" % repo if "/" in repo
                else "")
        fix = ("Download the model again and replace the folder "
               "— no picture was made.")
        if link:
            fix = ("Download the model again from %s and replace "
                   "the folder — no picture was made." % link)
        return ("That picture model (%s) is incomplete — a file "
                "in the folder is cut short or damaged, so it "
                "cannot load. %s" % (model_dir, fix))
    mismatch = ("size mismatch" in text
                or ("state_dict" in text
                    and ("missing key" in text
                         or "unexpected key" in text)))
    if not mismatch:
        return None
    sf = (variant or {}).get("single_file") or {}
    link = sf.get("url") or ""
    if not link:
        repo = (variant or {}).get("repo") or ""
        if "/" in repo:
            link = "https://huggingface.co/%s" % repo
    if link:
        fix = ("Download the right file for %s from %s and replace "
               "it — no picture was made." % (name, link))
    else:
        fix = ("Replace it with the right file for %s — no picture "
               "was made." % name)
    return ("That picture model (%s) does not match %s — its "
            "weights are for a different model, so it cannot "
            "load. %s" % (model_dir, name, fix))


# -- picture-generation hang guard (V38, Nov 21) -------------------
# A picture call used to run in-process with no time limit, so a
# stuck one sat at 100% CPU forever — the fp16 VAE decode that
# froze the friend's PC. Production generation now runs in a
# one-shot worker process (tools/image_gen_worker.py) with a
# time budget: when the budget runs out the whole process group
# is SIGKILLed, so the stuck job stops instead of eating the
# computer. Tests inject a factory and keep the in-process path.

_PLAIN_OOM_MESSAGE = (
    "The picture ran out of memory, so the computer stopped it "
    "before it could finish. No picture was made. Try a smaller "
    "picture — a bigger one needs more memory than this computer "
    "has free right now.")


def _picture_timeout_s(steps, size):
    """Seconds a picture job may run before the guard stops it.

    300 s to load the model + 150 s per inference step, scaled
    by area relative to 256x256, floored at 600 s and capped at
    one hour. Measured basis on this machine's CPU: a 256x256
    2-step picture took 286 s end to end (the formula gives
    600 s); a 512x512 4-step picture took ~26 min of UNet work
    in the V37 proof (the formula gives 2700 s). WREN_PICTURE_
    TIMEOUT_S overrides the budget (seconds, float) — for
    testing, and for a slow machine that needs more room.
    Never raises."""
    try:
        override = float(os.environ.get("WREN_PICTURE_TIMEOUT_S") or 0)
        if override > 0:
            return override
    except Exception:
        pass
    try:
        steps = max(1, int(steps))
        size = max(256, min(1024, int(size)))
    except Exception:
        steps, size = 2, 256
    budget = 300.0 + steps * 150.0 * (size / 256.0) ** 2
    return max(600.0, min(3600.0, budget))


def _plain_timeout_message(timeout_s):
    """Plain words for a stopped picture (plain-errors rule: say
    what went wrong AND what to do)."""
    if timeout_s >= 90:
        when = "%d minutes" % int(round(timeout_s / 60.0))
    else:
        when = "%d seconds" % int(round(timeout_s))
    return ("The picture got stuck, so I stopped it after %s instead "
            "of letting it keep eating the computer. No picture was "
            "made. Try a smaller picture or fewer steps. Pick SD "
            "Turbo in the Models tab for a 1-step picture — it is "
            "much faster." % when)


def _stderr_tail(err_bytes, limit=2000):
    """Last ~2 KB of a worker's stderr, as plain text."""
    try:
        text = err_bytes.decode("utf-8", errors="replace")
    except Exception:
        return ""
    text = text.strip()
    if len(text) > limit:
        text = text[-limit:]
    return text


def _parse_worker_stdout(out_bytes):
    """The worker's single JSON line, or None. The worker prints
    exactly one line, but a stray library print would land on
    stdout too — so the LAST parseable JSON object wins."""
    try:
        text = out_bytes.decode("utf-8", errors="replace")
    except Exception:
        return None
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    return None


def _kill_process_group(proc):
    """SIGKILL the worker's whole process group, so a stuck
    torch call dies with it instead of living on as an orphan
    eating CPU. Where process groups do not exist (Windows),
    kill just the child — the worker spawns no grandchildren,
    so that is enough there."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _run_worker(argv, timeout_s):
    """Run a one-shot worker with a time limit. Returns
    {"timed_out", "returncode", "pid", "data", "stderr_tail",
    "stopped"}: "data" is the worker's parsed stdout JSON (or
    None), and "stderr_tail" is the last of its stderr for the
    error message. On a timeout the whole process group is
    SIGKILLed and waited for, so the process is really gone
    when this returns. "stopped" is True when the owner pressed
    Stop while the worker ran (request_picture_stop kills the
    same process group) — the caller then says "Stopped — no
    picture was made." instead of the timeout words. Never
    raises for a worker failure — only for a failure to start
    the process at all."""
    global _CURRENT_WORKER
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            cwd=str(BASE), start_new_session=True)
    with _CURRENT_WORKER_LOCK:
        _CURRENT_WORKER = proc
    timed_out = False
    try:
        out_b, err_b = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_process_group(proc)
        out_b, err_b = proc.communicate()
        timed_out = True
    finally:
        with _CURRENT_WORKER_LOCK:
            if _CURRENT_WORKER is proc:
                _CURRENT_WORKER = None
    with _CURRENT_WORKER_LOCK:
        stopped = _STOP_REQUESTED
    if stopped:
        # The owner pressed Stop: the kill was theirs, not the
        # timeout's — even when the timeout fired at the same
        # moment, "Stopped" is the honest word.
        timed_out = False
    return {"timed_out": timed_out, "returncode": proc.returncode,
            "pid": proc.pid,
            "data": (None if (timed_out or stopped)
                     else _parse_worker_stdout(out_b)),
            "stderr_tail": _stderr_tail(err_b),
            "stopped": stopped}


class ImageRunner:
    """One picture-model slot: load on use, release when done.

    ``switches_path`` is a test hook only (see tools/voice.py);
    production passes none and the real self/switches.json is
    read. ``pipeline_factory`` is test-only injection: a callable
    taking a model path — a folder or a single-file checkpoint
    (V33) — and returning an object with a __call__ that returns
    an object with a ``.images`` list of PIL Images.
    Production passes None and gets the real diffusers pipeline.
    When a factory is injected the library check is skipped —
    the injected factory supplies the pipeline, so torch /
    diffusers need not be installed for the test to exercise the
    load / generate / release path. The production path always
    checks the libraries.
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
        self._last = None  # last generation metadata (or None)
        # Steps, guidance, and picture size follow the picked
        # variant, not the default.
        self.steps = self.variant["steps"]
        self.guidance = self.variant["guidance"]
        self.default_size = self.variant["default_size"]
        self.estimated_resident_gb = round(
            self.variant["size_approx_bytes"] / 1024 ** 3 + 0.5, 2)

    # -- state ---------------------------------------------------------
    @property
    def loaded(self):
        return self._pipe is not None

    @property
    def load_error(self):
        return self._load_error

    def _switch_off_reason(self):
        s = _read_switches(self.switches_path)
        if not s.get("master", True):
            return "Master switch is OFF — pictures are off. Turn the Master switch on in the Switches tab."
        if not s.get(SWITCH_IMAGE_GEN, False):
            return ("The Pictures switch is off (Switches tab). Turn "
                    "it on to make pictures.")
        return None

    def status(self):
        """Plain status for the Models screen. Never raises."""
        repo = self.variant["repo"]
        name = self.variant["name"]
        plain = self.variant.get("plain_name") or name
        size = self.variant["default_size"]
        size_gb = self.variant["size_approx_bytes"] / 1024 ** 3
        form = self.variant.get("form") or "folder"
        form_name = (self.model_dir.name if form == "single file"
                     else str(self.model_dir))
        note = (self._pick_note + " " if self._pick_note else "")
        if self._pipe is not None:
            return {"state": "loaded", "ok": True,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir),
                    "detail": (note + f"{name} loaded ({form} — "
                               f"{form_name}) "
                               f"({self._load_seconds:.1f} s to load). "
                               f"Ready to make {size}x{size} pictures."),
                    "error": "", "explain": EXPLAIN}
        reason = self._switch_off_reason()
        if reason is not None:
            return {"state": "disabled", "ok": False,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir), "detail": reason,
                    "error": reason, "explain": EXPLAIN}
        ok, reasons = hardware_gate(self._probe or probe_hardware())
        if not ok:
            detail = "This PC cannot run the picture model: " + " ".join(reasons)
            return {"state": "not_available_hardware", "ok": False,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir),
                    "detail": detail, "error": detail, "explain": EXPLAIN}
        if not self._factory_injected:
            missing = missing_libraries(*REQUIRED_LIBRARIES)
            if missing:
                # V36, Nov 18: the libraries install themselves
                # now, on the first picture request, in the
                # background — never just a pip command. "ready"
                # means a finished background install: fall
                # through to the model check.
                state, detail = picture_libraries_state()
                if state != "ready":
                    return {"state": state, "ok": False,
                            "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                            "model_dir": str(self.model_dir),
                            "detail": detail, "error": detail,
                            "explain": EXPLAIN}
        if not model_files_present(self.model_dir, self.variant["files"]):
            if form == "single file":
                sf = self.variant.get("single_file") or {}
                link = sf.get("url") or ("https://huggingface.co/%s"
                                         % repo)
                detail = (note + f"No picture model downloaded yet "
                          f"({self.model_dir.name}). Wren does not "
                          f"download picture models itself — you "
                          f"download it yourself: get {name} first "
                          f"(about {size_gb:.1f} GB, once, then it "
                          f"works offline) from {link} and put it in "
                          f"{self.model_dir.parent} (see "
                          f"MODEL_GUIDE.md).")
            else:
                detail = (note + f"No picture model downloaded yet "
                          f"({self.model_dir}). Wren does not "
                          f"download picture models itself — you "
                          f"download it yourself: get {name} first "
                          f"(about {size_gb:.1f} GB, once, then it "
                          f"works offline) from "
                          f"https://huggingface.co/{repo} and put "
                          f"its files in {self.model_dir} (see "
                          "MODEL_GUIDE.md).")
            return {"state": "missing_model", "ok": False,
                    "model_repo": repo, "model_name": plain, "variant": self.variant_key,
                    "model_dir": str(self.model_dir),
                    "detail": detail, "error": detail, "explain": EXPLAIN}
        # Nov 24: present is not whole — a folder with a file
        # cut short passed the presence gate and detonated at
        # load with a meta-tensor error. Refuse it here, with
        # plain words and where to get the whole model, instead
        # of attempting the load. A single-file pick is checked
        # against its recorded bytes when known.
        expected = None
        if form == "single file":
            expected = (self.variant.get("single_file") or {}).get(
                "bytes")
        if not model_files_whole(
                self.model_dir, self.variant["files"],
                sizes=FOLDER_WEIGHT_SIZES.get(repo),
                expected_bytes=expected):
            detail = (note + f"The picture model ({name}) on disk "
                      f"looks incomplete — a file is cut short or "
                      f"damaged, so it cannot load. Download it "
                      f"again from https://huggingface.co/{repo} "
                      f"and replace it (see MODEL_GUIDE.md) — no "
                      f"picture was made.")
            return {"state": "damaged_model", "ok": False,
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
                "detail": (note + f"Picture model ({form} — {form_name}) "
                           "downloaded but not loaded yet."),
                "error": "", "explain": EXPLAIN}

    # -- load / release --------------------------------------------------
    def load(self):
        """Returns (ok, detail). Load is attempted at most once
        after a failure (a failed load is cached, never retried
        on every picture); release() clears it for a retry."""
        if self._pipe is not None:
            return True, "Picture model already loaded."
        if self._load_attempted:
            return False, self._load_error
        # A real picture request starts the automatic library
        # install (status() only reports — it never downloads).
        # "installing" and "missing_library" (a recent failure)
        # are both reported without caching: the next request
        # re-checks, and finds the libraries installed once the
        # background install finishes.
        if (not self._factory_injected
                and missing_libraries(*REQUIRED_LIBRARIES)):
            _state, _detail = picture_libraries_state(start=True)
            if _state != "ready":
                return False, _detail
        st = self.status()
        # status() already ran the gate in order; only "not_loaded"
        # may proceed to a real load attempt. "installing" is not
        # a failure — the background install is still running, so
        # it is NOT cached: the next request re-checks and finds
        # the libraries installed once it finishes.
        if st["state"] == "installing":
            return False, st["detail"]
        if st["state"] != "not_loaded":
            # A gate state (switch off, missing
            # model, no hardware) is NOT a failed load and must
            # not be cached as one: the stale reason would keep
            # answering after the owner fixes the cause (switch
            # back on) until the model pick
            # changes or the app restarts. Only a real factory
            # exception below sets _load_attempted.
            return False, st["detail"]
        self._load_attempted = True
        try:
            t0 = time.perf_counter()
            if self._factory_injected:
                # Test factories take one argument (a model path).
                self._pipe = self._factory(self.model_dir)
            else:
                # The production factory needs the picked variant:
                # a single-file load uses the specific pipeline
                # class for the variant's family.
                self._pipe = self._factory(self.model_dir,
                                           self.variant_key)
            self._load_seconds = time.perf_counter() - t0
            return True, (f"{self.variant['name']} picture model loaded "
                          f"({self._load_seconds:.1f} s).")
        except Exception as exc:
            self._pipe = None
            mismatch = _weight_mismatch_message(
                exc, self.model_dir, self.variant)
            if mismatch is not None:
                self._load_error = mismatch
            else:
                self._load_error = (f"Picture model failed to load "
                                    f"({exc.__class__.__name__}: {exc}) — no "
                                    "pictures can be made until it loads.")
            return False, self._load_error

    def release(self):
        """Unload the pipeline (frees the ~4 GB). The model files on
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

    # -- generate --------------------------------------------------------
    def _generate_via_worker(self, prompt, output_path, seed, size):
        """Production generate(): the load + run happen in a
        one-shot worker process with a time limit (see the hang
        guard above), so a stuck picture is stopped instead of
        sitting there eating the computer forever. The pre-flight
        is the same gates load() runs — switches, hardware,
        model files, libraries — just without loading a pipeline
        in this process: the worker loads its own copy, and
        holding one here would only waste ~4 GB of RAM while it
        works (and could tip a small PC into out-of-memory).
        Returns the same dict shape as generate()."""
        global _STOP_REQUESTED
        t0 = time.perf_counter()
        # A fresh attempt clears any earlier stop: a stop only
        # ever applies to the picture that was running when the
        # owner pressed it.
        with _CURRENT_WORKER_LOCK:
            _STOP_REQUESTED = False

        def _fail(error, outcome, detail="", device=""):
            """Log the decision, then return the failure dict."""
            _log_picture_decision(
                prompt, outcome, device=device,
                wait_s=time.perf_counter() - t0,
                detail=detail or error)
            return {"ok": False, "path": None, "seconds": None,
                    "error": error}

        if self._pipe is not None:
            self.release()
        if missing_libraries(*REQUIRED_LIBRARIES):
            _state, _detail = picture_libraries_state(start=True)
            if _state != "ready":
                return _fail(_detail, "libraries")
        st = self.status()
        if st["state"] == "installing":
            return _fail(st["detail"], "libraries")
        if st["state"] != "not_loaded":
            # Gate states are not cached as load failures (see
            # load() above): the owner may fix the cause right
            # after, and the next ask must see the fixed state.
            _outcome = {"disabled": "switch",
                        "not_available_hardware": "hardware",
                        "missing_library": "libraries",
                        "missing_model": "model",
                        "damaged_model": "model",
                        "unavailable": "worker_error"}.get(
                            st["state"], "worker_error")
            return _fail(st["detail"], _outcome)
        # V40.2 (Dec 1, picture fixes): re-check the card at
        # generation time. The install may have seen a graphics
        # card, but if torch cannot see it now (missing or old
        # driver) the picture would silently run on the CPU and
        # time out after an hour — refuse plainly instead, and
        # say to update the driver.
        _device, _low = _picture_device()
        _gpu = detect_picture_gpu()
        if _device == "cpu" and _gpu.get("has_gpu"):
            _name = _gpu.get("name") or "your graphics card"
            return _fail(("Your graphics card (%s) is not usable "
                          "right now — Wren cannot see it, so a "
                          "picture would run on the CPU and take "
                          "far too long. Update the NVIDIA driver "
                          "and try again — no picture was made."
                          % _name),
                         "hardware",
                         detail=("card %s detected but torch "
                                 "cannot see it" % _name),
                         device="cpu")
        job = {"model_dir": str(self.model_dir),
               "variant_key": self.variant_key,
               "prompt": prompt, "seed": seed, "size": size,
               "steps": self.steps, "guidance": self.guidance,
               "output_path": str(Path(output_path))}
        timeout_s = _picture_timeout_s(self.steps, size)
        job_path = None
        try:
            with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".json", delete=False) as fh:
                json.dump(job, fh)
                job_path = fh.name
            _picture_progress_start(prompt)
            try:
                res = _run_worker(
                    [sys.executable, "-m", "tools.image_gen_worker",
                     job_path], timeout_s)
            except Exception as exc:
                return _fail(("The picture worker could not even "
                              "start (%s: %s) — no picture was "
                              "made." % (exc.__class__.__name__,
                                         exc)),
                             "worker_error")
            finally:
                _picture_progress_stop()
        finally:
            if job_path:
                try:
                    Path(job_path).unlink()
                except Exception:
                    pass
        # The worker saves atomically (temp file + rename),
        # so a kill mid-save leaves only this .tmp sibling behind
        # — never a half-written PNG at the final path. Drop it
        # on every failure below.
        _tmp_path = Path(str(Path(output_path)) + ".tmp")

        def _drop_tmp():
            try:
                _tmp_path.unlink()
            except Exception:
                pass

        # The device the worker actually ran on, for the
        # decision log (and for the stopped / timeout words).
        _dev, _ = _picture_device()
        if res.get("stopped"):
            _drop_tmp()
            return _fail(_STOPPED_MESSAGE, "stopped", device=_dev)
        if res["timed_out"]:
            _drop_tmp()
            return _fail(_plain_timeout_message(timeout_s), "timeout",
                         device=_dev)
        if res["returncode"] == -9:
            # Killed by the operating system's out-of-memory
            # killer (Linux SIGKILL, returncode -9): the worker
            # died before it could report anything itself.
            _drop_tmp()
            return _fail(_PLAIN_OOM_MESSAGE, "worker_error",
                         detail="worker killed (out of memory)",
                         device=_dev)
        data = res["data"]
        if isinstance(data, dict) and data.get("ok"):
            seconds = data.get("seconds")
            out = Path(output_path)
            if not (out.is_file() and out.stat().st_size > 0):
                # The worker said it finished but there is no
                # picture file — never report success for a
                # missing file (the chat would name a file that
                # is not there).
                _drop_tmp()
                return _fail(("The picture worker said it "
                              "finished, but no picture file is "
                              "there. No picture was made — try "
                              "again."),
                             "worker_error", device=_dev)
            _drop_tmp()
            self._last = {"prompt": prompt, "path": str(out),
                          "size": size, "steps": self.steps,
                          "seconds": seconds,
                          "model_repo": self.variant["repo"],
                          "seed": seed}
            _log_picture_decision(prompt, "success", device=_dev,
                                  wait_s=time.perf_counter() - t0)
            return {"ok": True, "path": str(out), "seconds": seconds,
                    "error": "", "size": size, "steps": self.steps,
                    "model_repo": self.variant["repo"]}
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
        elif res["stderr_tail"]:
            err = ("Picture generation failed — the picture worker "
                   "stopped without making a picture. Last thing it "
                   "said: %s" % res["stderr_tail"])
        else:
            err = ("Picture generation failed — the picture worker "
                   "stopped without making a picture, and said "
                   "nothing about why. Try again, or try a smaller "
                   "picture.")
        _drop_tmp()
        return _fail(err, "worker_error", device=_dev)

    def generate(self, prompt, output_path, seed=None, size=None):
        """Make one picture from words. Load-on-use: loads first if
        needed. Returns {"ok", "path"/None, "error", "seconds", ...}.
        Never writes a file when it cannot honestly generate, and
        never touches the network. The picture size defaults to the
        picked variant's default size (512 for the 1.5 family, 1024
        for SDXL)."""
        prompt = (prompt or "").strip()
        if not prompt:
            return {"ok": False, "path": None, "seconds": None,
                    "error": "I need some words to make a picture from — "
                             "the prompt was empty."}
        if len(prompt) > 500:
            prompt = prompt[:500]
        size = int(size) if size else self.default_size
        size = max(256, min(1024, size))
        if not self._factory_injected:
            # Production: the generation runs in a one-shot worker
            # process with a time limit (see _generate_via_worker)
            # — a stuck picture is stopped instead of sitting
            # there eating the computer forever. Tests inject a
            # factory and keep the in-process path below, exactly
            # as before.
            return self._generate_via_worker(prompt, output_path,
                                             seed, size)
        ok, detail = self.load()
        if not ok:
            _log_picture_decision(
                prompt, _gate_outcome_for_detail(detail),
                detail=detail)
            return {"ok": False, "path": None, "seconds": None,
                    "error": detail}
        tmp = None
        try:
            t0 = time.perf_counter()
            kwargs = {"prompt": prompt,
                      "num_inference_steps": self.steps,
                      "guidance_scale": self.guidance}
            if seed is not None:
                try:
                    import torch
                    # V37 (Nov 19, GPU fix): the seed generator
                    # must live on the same device as the
                    # pipeline — a CPU generator handed to a
                    # CUDA pipeline fails inside the call
                    # (PyTorch wants the generator on the device
                    # it draws on). _picture_device reads the
                    # same torch state the factory used, so this
                    # matches the pipe; on a CPU machine it is
                    # exactly "cpu", as before.
                    _gen_device, _ = _picture_device()
                    kwargs["generator"] = torch.Generator(
                        _gen_device).manual_seed(int(seed))
                except Exception:
                    pass  # seed is a nicety, never a failure
            # V37 (Nov 19): run inference under
            # torch.inference_mode() so PyTorch does not build
            # the autograd graph — that graph is pure peak
            # memory during a picture. torch is not installed
            # everywhere (tests inject a fake pipe with no
            # torch at all), so a missing import falls back
            # to a plain call instead of failing.
            try:
                import torch as _torch
                _no_grad = _torch.inference_mode()
            except Exception:
                _no_grad = contextlib.nullcontext()
            with _no_grad:
                result = self._pipe(**kwargs)
            image = result.images[0]
            if (image.width, image.height) != (size, size):
                image = image.resize((size, size))
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            # Save to a temp sibling and move into place, like the
            # worker does: a save failure must never leave a
            # half-written PNG at the final path.
            tmp = out.with_name(out.name + ".tmp")
            image.save(str(tmp), format="PNG")
            os.replace(tmp, out)
            tmp = None
            seconds = time.perf_counter() - t0
            self._last = {"prompt": prompt, "path": str(out),
                          "size": size, "steps": self.steps,
                          "seconds": seconds,
                          "model_repo": self.variant["repo"],
                          "seed": seed}
            _dev, _ = _picture_device()
            _log_picture_decision(prompt, "success", device=_dev,
                                  wait_s=seconds)
            return {"ok": True, "path": str(out), "seconds": seconds,
                    "error": "", "size": size, "steps": self.steps,
                    "model_repo": self.variant["repo"]}
        except Exception as exc:
            if tmp is not None:
                try:
                    tmp.unlink()
                except OSError:
                    pass
            _log_picture_decision(
                prompt, "worker_error",
                detail="%s: %s" % (exc.__class__.__name__, exc))
            return {"ok": False, "path": None, "seconds": None,
                    "error": (f"Picture generation failed "
                              f"({exc.__class__.__name__}: {exc}) — no "
                              "picture was made.")}

    @property
    def last_generation(self):
        return dict(self._last) if self._last else None


# -- process-wide singleton (the app holds one picture slot) ---------
_instance = None


def get_image_runner():
    global _instance
    if _instance is None:
        _instance = ImageRunner()
    return _instance


def reset_image_runner():
    global _instance
    if _instance is not None:
        _instance.release()
    _instance = None


def picture_health_line(switches=None, base=None):
    """One plain-words line for the Models tab: which picture
    step is missing, if any — switch, libraries, model, card.
    Reads the live state and never starts a download (the
    libraries probe runs with start=False). Never raises; on
    any failure the line says the check itself could not run."""
    try:
        sw = dict(switches) if isinstance(switches, dict) \
            else _read_switches()
        if not sw.get("master", True):
            switch_part = "switch OFF (Master switch is off)"
        elif sw.get(SWITCH_IMAGE_GEN, False):
            switch_part = "switch ON"
        else:
            switch_part = ("switch OFF — turn it on in the "
                           "Switches tab")
        # Libraries: installed / installing since when / failed
        # when / not installed yet.
        try:
            lib_state, _lib_detail = picture_libraries_state()
        except Exception:
            lib_state = "missing_library"
        if lib_state == "ready":
            lib_part = "libraries installed"
        elif lib_state == "installing":
            when = _install_time_str(
                _read_picture_install_status().get("at"))
            lib_part = ("libraries installing since %s" % when
                        if when else "libraries installing")
        elif lib_state == "missing_library":
            _st = _read_picture_install_status()
            when = _install_time_str(_st.get("at"))
            if _st.get("status") == "failed":
                lib_part = ("libraries install failed%s"
                            % (" at %s" % when if when else ""))
            else:
                lib_part = "libraries not installed yet"
        else:
            lib_part = "libraries: %s" % lib_state
        # Model: present / missing / incomplete, with the actual
        # size on disk.
        try:
            r = get_image_runner()
            mdir = Path(r.model_dir)
            size = _model_size_bytes(mdir)
            size_s = _bytes_str(size)
            form = r.variant.get("form") or "folder"
            expected = None
            if form == "single file":
                expected = (r.variant.get("single_file") or {}).get(
                    "bytes")
            if not model_files_present(mdir, r.variant["files"]):
                if size > 0:
                    model_part = ("no picture model yet — the "
                                  "folder has %s so far" % size_s)
                else:
                    model_part = "no picture model downloaded yet"
            elif not model_files_whole(
                    mdir, r.variant["files"],
                    sizes=FOLDER_WEIGHT_SIZES.get(r.variant["repo"]),
                    expected_bytes=expected):
                model_part = ("picture model incomplete (%s on "
                              "disk) — download it again" % size_s)
            else:
                model_part = ("model %s ready (%s)"
                              % (r.variant["name"], size_s))
        except Exception:
            model_part = "model could not be checked"
        # Card: actually usable / name only / no card (CPU).
        try:
            gpu = detect_picture_gpu()
            try:
                import torch as _torch
                _cuda = bool(_torch.cuda.is_available())
                _name = None
                if _cuda:
                    try:
                        _name = _torch.cuda.get_device_name(0)
                    except Exception:
                        _name = None
            except Exception:
                _cuda = False
                _name = None
            if _cuda:
                card_part = ("graphics card usable%s"
                             % (" (%s)" % _name if _name else ""))
            elif gpu.get("has_gpu"):
                card_part = ("graphics card found by name only "
                             "(%s) — Wren cannot see it, check the "
                             "driver" % (gpu.get("name")
                                        or "unknown card"))
            elif gpu.get("name"):
                card_part = ("graphics card (%s) is not NVIDIA — "
                             "pictures run on the CPU"
                             % gpu.get("name"))
            else:
                card_part = ("no graphics card — pictures run on "
                             "the CPU")
        except Exception:
            card_part = "graphics card could not be checked"
        return ("Pictures: %s; %s; %s; %s."
                % (switch_part, lib_part, model_part, card_part))
    except Exception:
        return "Pictures: the picture check could not run."


def image_status(switches_path=None, runner=None):
    """Diagnostics-row content for the Models screen (never raises)."""
    r = runner if runner is not None else get_image_runner()
    if switches_path is not None:
        r.switches_path = switches_path
    st = r.status()
    name = r.variant["name"]
    if st["ok"]:
        fix = ""
    elif st["state"] in ("missing_model", "damaged_model", "not_loaded"):
        fix = ("WHAT: " + st["detail"] + "\nWHERE: Models tab, "
               f"Pictures slot ({name}).\nWHAT TO DO: Download the "
               "model first, then turn the Pictures switch on.")
    else:
        fix = ("WHAT: " + st["detail"] + "\nWHERE: Models tab, "
               f"Pictures slot ({name}).\nWHAT TO DO: See the detail "
               "above — on an old PC like the T430 this slot honestly "
               "cannot run.")
    return {"ok": st["ok"], "state": st["state"], "detail": st["detail"],
            "explain": EXPLAIN, "model_repo": st["model_repo"],
            "variant": st["variant"],
            "model_dir": str(r.model_dir), "fix": fix}


# Bare drawing asks (Fix 6): "draw a cat" / "paint a sunset" /
# "sketch a dog" — natural phrasings with no "picture" word in
# them. The idiom guard keeps chat out of the picture door:
# "draw a blank", "draw a conclusion", "draw attention to",
# "paint the town red" are things people say, not pictures.
_DRAW_IDIOMS = frozenset({
    "blank", "conclusion", "attention", "line", "breath", "straw",
    "town", "plan", "distinction", "comparison", "bead", "bath",
})


def _bare_draw_match(stripped):
    """Subject of a bare "draw a cat" / "paint a sunset" ask, or
    None when the turn is not one (or is one of the guarded
    idioms, or is negated). ``stripped`` is the politeness-
    stripped turn. Never raises."""
    import re as _re
    try:
        from tools import phrase_match as _pm
    except Exception:
        return None
    try:
        m = _re.search(
            r"\b(?:draw|paint|sketch)\s+(?:me\s+)?(?:a\s+|an\s+)?"
            r"(.+?)\s*$", stripped or "", _re.I)
        if not m:
            return None
        subject = (m.group(1) or "").strip().strip("\"'")
        if not subject:
            return None
        # Judge the first content word, skipping a leading
        # article: "paint the town red" must be judged by
        # "town", not "the".
        words = subject.split()
        while words and words[0].lower().strip(".,!?") in (
                "a", "an", "the"):
            words.pop(0)
        head = words[0].lower().strip(".,!?") if words else ""
        if head in _DRAW_IDIOMS:
            return None
        if _pm.negated_before(stripped, m.start()):
            return None
        return subject
    except Exception:
        return None


def handle_chat_turn(text, switches=None, base=None, runner=None):
    """A picture ask in chat: "make a picture of a cat", "draw
    me a picture of the fence". The picture lands in runs/ and
    the reply names the file. Forgiving (Nov 14): politeness
    around the ask lands, and a negation before the verb
    refuses it. With the image_gen switch off, or no model
    installed, the refusal is plain — never a fake file.

    Self-expression (V26): "show me what you're thinking" /
    "draw what you're thinking about the garden" draws a
    picture of the current thought (or the named thing) —
    see tools/thought_picture.py for the gate. ``runner`` is
    a test hook only (an object with generate(prompt, path));
    production passes none and gets the real picture runner.
    Never raises."""
    import re as _re
    import time as _time
    try:
        from tools import phrase_match as _pm
        from tools import thought_picture as _tp
        # "No pictures" / "pictures are ok again" — the
        # owner's word about pictures at all, recorded here.
        _pref_reply = _tp.handle_picture_preference(text, base)
        if _pref_reply is not None:
            return _pref_reply
        # The thought ask, before the plain picture ask: it
        # has no "picture" word in it ("show me what you're
        # thinking"), so the plain branch below would miss it.
        _show = _tp.parse_show_thought(text)
        if _show is not None:
            sw = dict(switches or {})
            # The Master switch stops it silently: fall through to
            # the brain, which answers in words — no picture,
            # no announcement.
            _ok, _code, _msg = _tp.gate(switches, base)
            if not _ok:
                if _code == "owner_no":
                    _thought = _tp.current_thought(base)
                    _words = (_thought or {}).get("text") or ""
                    return (_msg + (_words and
                            " Here it is in words: %s" % _words
                            or ""))
                if _code == "image_off":
                    return (_msg + " Say 'turn on the Pictures "
                            "switch' and I will draw it.")
                return _msg
            _topic = _show.get("topic")
            if _topic:
                _prompt = _topic
                _thought_text = _topic
            else:
                _thought = _tp.current_thought(base)
                if _thought is None:
                    return ("I don't have a particular thought "
                            "to draw right now — tell me what to "
                            "draw, or ask again when I've been "
                            "thinking about something.")
                _prompt = _thought["text"]
                _thought_text = _thought["text"]
            _result = _tp.draw_thought(
                _prompt, switches=switches, base=base, runner=runner)
            if not _result.get("ok"):
                _err = _result.get("error") or "no reason given"
                return ("I could not draw that (%s). Here it is "
                        "in words: %s" % (_err, _thought_text))
            return _tp.impression_line(_thought_text,
                                       _result["path"])
        sw = dict(switches or {})
        if not sw.get("image_gen"):
            # Only answer when the turn is a picture ask at all.
            stripped0 = _pm.strip_politeness_keep_case(text or "")
            _is_ask = bool(_re.search(
                r"\b(?:make|draw|generate|create|paint)\s+"
                r"(?:me\s+)?(?:a\s+|an\s+)?(?:picture|image|"
                r"drawing|painting)\b", stripped0, _re.I))
            if not _is_ask:
                # Bare drawing asks count too ("draw a cat").
                _is_ask = _bare_draw_match(stripped0) is not None
            if not _is_ask:
                return None
            _log_picture_decision(text, "switch",
                                  detail="image_gen switch off")
            return ("The image_gen switch is OFF — turn it on "
                    "first.")
        stripped = _pm.strip_politeness_keep_case(text or "")
        m = _re.search(
            r"\b(?:make|draw|generate|create|paint)\s+(?:me\s+)?"
            r"(?:a\s+|an\s+)?(?:picture|image|drawing|painting)"
            r"\s+(?:of\s+)?(.+?)\s*$", stripped, _re.I)
        prompt = None
        if m:
            if _pm.negated_before(stripped, m.start()):
                return None
            prompt = m.group(1).strip().strip("\"'")
        else:
            # "make a picture" with no prompt yet — ask what of.
            m0 = _re.search(
                r"\b(?:make|draw|generate|create|paint)\s+(?:me\s+)?"
                r"(?:a\s+|an\s+)?(?:picture|image|drawing|painting)"
                r"\s*$", stripped, _re.I)
            if m0 and not _pm.negated_before(stripped, m0.start()):
                _log_picture_decision(text, "no_prompt")
                return ("What should the picture be of?")
            # Bare drawing asks: "draw a cat", "paint a sunset".
            prompt = _bare_draw_match(stripped)
            if prompt is None:
                return None
        if not prompt:
            _log_picture_decision(text, "no_prompt")
            return ("What should the picture be of?")
        root = Path(base) if base else BASE
        out_dir = root / "runs"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = _time.strftime("%Y%m%d-%H%M%S")
        out = str(out_dir / ("picture-%s.png" % stamp))
        runner = runner if runner is not None else get_image_runner()
        result = runner.generate(prompt, out)
        if not isinstance(result, dict) or not result.get("ok"):
            err = result.get("error") if isinstance(result, dict) \
                else "no reason given"
            err = err or "no reason given"
            if err == _STOPPED_MESSAGE:
                # The owner pressed Stop: say exactly that, not
                # "I could not draw that (Stopped...)".
                return _STOPPED_MESSAGE
            # A stand-in runner (tests) does not log its own
            # decisions — the real runner already logged this
            # one in generate(), so never log twice.
            if not isinstance(runner, ImageRunner):
                _log_picture_decision(prompt, "worker_error",
                                      detail=err)
            return ("I could not draw that (%s)." % err)
        # A stand-in runner (tests) does not log its own
        # decisions — the real runner already logged this one.
        if not isinstance(runner, ImageRunner):
            _log_picture_decision(prompt, "success")
        # The reply names the file the chat looks up: the
        # runner's own path when it gave one, else the path
        # generation was asked to write to — never "None"
        # (V37, Nov 20: "%s" % path or out parses as
        # ("%s" % path) or out, so a runner that returned
        # ok without a path replied "Picture saved to None."
        # and the chat's picture regex never matched, so the
        # picture silently never showed).
        return ("Picture saved to %s." % (result.get("path") or out))
    except Exception:
        return None
