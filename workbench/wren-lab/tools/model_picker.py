"""Model slot picker (V19) — choose which model goes in
which slot, instead of only auto.

One dropdown per GGUF slot on the Models tab: the main brain,
Programming, Security, Vision, Reasoner — plus three parallel
brain slots (Brain 1, Brain 2, Brain 3). Each dropdown lists
the GGUF files on disk plus "auto"; each slot is picked
individually, or just one brain runs.

- "auto" means the usual fallback chain for that slot
  (tools/brain.py route()). For Brain 2 auto means the critic
  pick (the first different model, as tools/two_model.py
  picks it); for Brain 3 auto means the next brain-chain
  model on disk after Brains 1 and 2. An auto that finds no
  model means that brain simply does not run — never a guess.
- A pick is stored in self/model_picks.json (one file, one
  purpose — like self/runner.json for the runner choice),
  written atomically. A pick names a file; it is honoured by
  tools/brain.py route(), so the pick is what Wren actually
  runs on — a pick that changed nothing would be hollow.
- The recorded runner decides what a pick can run on
  (tools/runner_choice.py): Vision on a GPT4All install is
  refused plainly at pick time — GPT4All cannot see images,
  so the pick could never work, and the picker says so
  instead of storing a dead pick. A Vision pick also needs
  its mmproj (vision projector) on disk. Any other GGUF pick
  runs on either runner, so it is stored. Nothing here ever
  switches runners — the record is read, never rewritten.
- Three brains RUNNING at once is the parallel-multitasking
  piece (tools/parallel_brains.py): when brains_status()
  says "together" and the parallel switches allow it, the
  three picked brains load and generate at the same time;
  otherwise they run one at a time on Brain 1, with the
  plain reason. What this module decides is the RAM shape
  (brains_status()): "together" when the three picked
  brains' estimated resident cost plus headroom fits in
  measured RAM, else "sequential" — one at a time — with
  the plain numbers. A weak machine does less, never
  broken, never claimed as parallel.
- The Music and Picture slots have dropdowns too, but not GGUF
  ones: Music lists the MusicGen variants (small, medium, large)
  and Picture lists the picture models (SD 1.5, SD Turbo, SDXL
  Turbo, SDXL base) — see tools/music_gen.py VARIANTS and
  tools/image_gen.py VARIANTS, the only models listed anywhere.
  A pick is stored under "music" / "picture" in the same picks
  file, and is refused plainly when it is not a model of that
  kind, or when this PC cannot honestly run it (the hardware
  gate fails, or the variant needs more RAM than this PC has).
  Signal has no dropdown: it holds no model at all. The picker
  says so in the GUI instead of pretending. The background
  thinker is not a slot either — its pick already lives on the
  Models tab ("Second model for background thinking"), and
  stays there.
- Browse (V19): every dropdown also has a Browse… button, so a
  model does not have to live in models/ — a brain model can be
  a .gguf file anywhere on the PC, and a music/picture model
  can be a folder anywhere on the PC. The pick stores the FULL
  PATH (not just the file name); the dropdown shows the file
  name, and the full path is in the status line. A browsed file
  or folder that has moved or been deleted since is a plain
  refusal naming the path, never a crash and never a silent
  swap — the same stale-pick fall-through as a models/ pick.
- Startup load (V19): startup_load() loads the stored picks
  back when Wren starts, so the owner never re-picks or
  re-loads after a restart. The main brain loads first; the
  other two brains load with it only when brains_status() says
  they fit together — otherwise they stay picked-but-not-loaded
  until needed. A model cannot stay in memory through a
  shutdown (memory clears when the program closes), so what
  survives is the pick, and startup loads it back. Master OFF
  or Master OFF means nothing is loaded at startup.

Stdlib only. Never raises.
"""

import json
from pathlib import Path

from tools import brain
from tools import gen_slots
from tools import image_gen
from tools import music_gen
from tools import runner_choice
from tools import safe_io
from tools.gen_slots import hardware_gate, probe_hardware, ram_advice

BASE = Path(__file__).resolve().parent.parent
PICKS_FILE = "model_picks.json"
AUTO = "auto"

# The five GGUF slots that take a pick, in slot order. "chain"
# is the brain.CHAINS key the slot's auto fallback uses.
PICKABLE_SLOTS = [
    {"key": "brain", "label": "Main brain", "chain": "brain",
     "purpose": "General talk, planning, and project work."},
    {"key": "coder", "label": "Programming", "chain": "coder",
     "purpose": "Write, fix, and review code and scripts."},
    {"key": "security", "label": "Security", "chain": "security",
     "purpose": "Lab explanation only — it authorizes nothing."},
    {"key": "vision", "label": "Vision", "chain": "vision",
     "purpose": "Seeing — describing a local picture. Needs its "
                "vision projector file (mmproj) as well."},
    {"key": "reasoner", "label": "Reasoner", "chain": "reasoner",
     "purpose": "Slow, careful work — derive it, show the "
                "method, check the units."},
]

# The three parallel brain slots, in order. Brain 1 IS the
# main-brain slot above — one stored pick, shown once, as
# "Brain 1 — main brain". Brains 2 and 3 are extra picks for
# the parallel-multitasking piece (tools/parallel_brains.py):
# they are stored now and run when the RAM shape allows, so
# the picker never promises a run it cannot make.
BRAIN_SLOTS = [
    {"key": "brain", "label": "Brain 1 — main brain"},
    {"key": "brain2", "label": "Brain 2"},
    {"key": "brain3", "label": "Brain 3"},
]

# Every key set_pick() accepts, in GUI row order: the three
# brains first, then the other GGUF slots.
PICKER_ROWS = [
    {"key": "brain", "label": "Brain 1 — main brain"},
    {"key": "brain2", "label": "Brain 2"},
    {"key": "brain3", "label": "Brain 3"},
    {"key": "coder", "label": "Programming"},
    {"key": "security", "label": "Security"},
    {"key": "vision", "label": "Vision"},
    {"key": "reasoner", "label": "Reasoner"},
    {"key": "music", "label": "Music"},
    {"key": "picture", "label": "Picture"},
]

PICKABLE_KEYS = tuple(row["key"] for row in PICKER_ROWS)
_GGUF_SLOT_KEYS = tuple(d["key"] for d in PICKABLE_SLOTS)

# A picked file no chain knows is still a real model only if
# it is at least this big — the same fake guard as route()'s
# half-expected-size rule, for files with no expected size.
_MIN_OFF_CHAIN_GB = 0.25


# Files in models/ that are NOT chat brains and must never be
# offered or stored as one (V31): the memory helpers — the
# embedder (all-MiniLM, which turns words into numbers so Wren
# can search its memory) and the re-ranker (ms-marco-MiniLM) —
# and the vision projector files (mmproj), which are not
# language models at all. A brain slot holding one of these
# could never talk, and the picker used to offer them all:
# Bunny's tester picked the embedder as Brain 2 (Nov 16), and
# the slot could only fall back to the chain with a message
# that said the file was "not on disk" when it was right
# there. Matched by name, so a future helper with the same
# shape is caught too — no chat brain is ever called MiniLM
# or mmproj.
def _non_brain_reason(filename):
    """Plain words for why a file is not a chat brain, or None
    when it can be one. Never raises."""
    try:
        low = (filename or "").lower()
        if not low:
            return None
        if "minilm" in low:
            return ("That file is the memory helper, not a brain "
                    "— it turns words into numbers so Wren can "
                    "search its memory, and it cannot talk.")
        if ".mmproj" in low:
            return ("That file is the vision projector, not a "
                    "brain — it helps a vision model see, and it "
                    "cannot talk on its own.")
        return None
    except Exception:
        return None


def is_brain_model(filename):
    """True when a file name can be a chat brain. Never raises."""
    return _non_brain_reason(filename) is None


def non_brain_refusal(filename):
    """{"ok": False, "error": ...} when a file is not a chat
    brain, else None. Never raises."""
    reason = _non_brain_reason(filename)
    if reason is None:
        return None
    return {"ok": False, "error": (
        reason + " Pick a chat brain (a Dolphin or Qwen model), "
        "or leave the slot on auto.")}


def _tree_base(models_dir=None, base=None):
    """Tree root for the picks file: an explicit base wins,
    else the parent of models_dir, else this tree's root.
    (Tests pass a tmp models dir, so the picks they write
    land in the tmp tree, never in the real self/.)"""
    if base is not None:
        return Path(base)
    if models_dir:
        return Path(models_dir).parent
    return BASE


def _picks_path(models_dir=None, base=None):
    return _tree_base(models_dir, base) / "self" / PICKS_FILE


def read_picks(models_dir=None, base=None):
    """The stored picks, or {} when there are none / the file
    is unreadable / it is not a dict. Never raises."""
    try:
        data = json.loads(_picks_path(models_dir, base).read_text(
            encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def get_pick(slot_key, models_dir=None, base=None):
    """The stored pick for one slot: a model file name, or ""
    for auto. Never raises."""
    try:
        pick = read_picks(models_dir, base).get(slot_key) or ""
    except Exception:
        return ""
    return pick if isinstance(pick, str) else ""


def all_picks(models_dir=None, base=None):
    """Every stored non-auto pick: {slot key: file name}.
    Never raises."""
    try:
        return {k: v for k, v in read_picks(models_dir, base).items()
                if k in PICKABLE_KEYS and isinstance(v, str) and v}
    except Exception:
        return {}


def list_choices(models_dir=None):
    """The dropdown values for any slot: "auto" first, then
    the GGUF files on disk that can be a chat brain, sorted
    by name. The memory helpers (MiniLM) and the vision
    projector files (mmproj) are never listed — they are not
    brains and could never talk. The live trained brain is
    listed too, by its file name: it lives in
    self/ml_adapters/, not models/, so the listing adds it
    from the registry instead of the models/ scan — only the
    live export is ever offered (its file verified still
    there and whole), and picking it stores its full path
    (see set_pick). A missing or unreadable models dir is
    ["auto"], never a crash."""
    try:
        found = brain.scan_models(models_dir) or {}
    except Exception:
        found = {}
    names = sorted(n for n in found if is_brain_model(n))
    try:
        from tools import ml_export as _export
        trained = _export.active_exported_brain(
            base=_tree_base(models_dir))
        if trained:
            tname = Path(trained["path"]).name
            if tname and tname not in names:
                names.append(tname)
                names.sort()
    except Exception:
        pass
    return [AUTO] + names


# --- Browsed picks (V19) -------------------------------------------
# A pick can name a model outside models/: a .gguf file anywhere
# for the brain slots, a model folder anywhere for Music/Picture.
# The stored value is then the full path, not a bare file name.
# The dropdown shows the file/folder name; the full path is in
# the status line. A path pick is recognised by looking like a
# path (a separator, or a drive letter) — a bare file name or a
# variant key never contains one.

def is_path_pick(value):
    """True when a stored pick value is a full path, not a bare
    file name or a variant key. Never raises."""
    try:
        if not isinstance(value, str) or not value:
            return False
        return ("/" in value or "\\" in value
                or (len(value) > 1 and value[1] == ":"))
    except Exception:
        return False


def display_pick(pick):
    """The dropdown text for a stored pick: "auto" when nothing
    is picked, the file/folder name for a path pick, the value
    itself otherwise. Never raises."""
    try:
        if not pick:
            return AUTO
        if is_path_pick(pick):
            return Path(pick).name or pick
        return pick
    except Exception:
        return pick or AUTO


def _route_identity(route):
    """What identifies a resolved route's file: the on-disk path
    when there is one, else the file name. Two different files
    with the same name in different folders are different
    models — comparing bare names would wrongly call them one.
    Never raises."""
    try:
        on_disk = (route or {}).get("on_disk") or {}
        return on_disk.get("path") or (route or {}).get("file")
    except Exception:
        return None


# GGUF architecture -> vision chain key, for browsed vision
# files (the chain table cannot know them — they are not in
# any chain). The architecture strings are the GGUF
# general.architecture values llama.cpp writes for these
# models.
_VISION_ARCH_KEYS = {"qwen2vl": "qwen2vl-7b",
                     "qwen2_5_vl": "qwen25vl-7b"}


def _vision_mmproj_for_path(model_path, models_dir=None):
    """mmproj full path for a browsed vision file: beside the
    file first (its own folder), then models/. The projector
    must match the file's architecture when it can be measured;
    when it cannot be measured, any Qwen-VL projector name
    counts, and the load still fails plainly if the pairing is
    wrong. None when no projector is findable. Never raises."""
    try:
        names = []
        measured = brain.gguf_parameter_count(model_path)
        arch = (measured.get("architecture")
                if measured.get("ok") else None)
        key = _VISION_ARCH_KEYS.get(arch) if arch else None
        if key is not None:
            names = list(brain.VISION_MMPROJ.get(key, []))
        else:
            for _k in brain.VISION_MMPROJ:
                names += list(brain.VISION_MMPROJ[_k])
        folder = Path(model_path).parent
        for name in names:
            if (folder / name).is_file():
                return str(folder / name)
        d = Path(models_dir) if models_dir else brain.MODELS_DIR
        for name in names:
            if (d / name).is_file():
                return str(d / name)
        return None
    except Exception:
        return None


def _validate_gguf_path(path):
    """(ok, error, entry) for a browsed .gguf file: it must
    exist, be a file, end .gguf, have a readable GGUF header,
    pass the launch verdict (whole header, tail, fingerprint),
    be a chat brain at all (not the memory helper or the vision
    projector), and be at least _MIN_OFF_CHAIN_GB. entry is the
    on-disk record scan_models() would have made for it. Never
    raises."""
    try:
        p = Path(path)
        if not p.exists():
            return False, ("There is no file at %s — nothing "
                           "changed." % path), None
        if not p.is_file():
            return False, ("%s is not a file — nothing changed."
                           % path), None
        if p.suffix.lower() != ".gguf":
            return False, ("%s is not a .gguf model file — nothing "
                           "changed." % path), None
        hdr = brain.read_gguf_header(p)
        if not hdr.get("ok"):
            return False, ("That file does not have a readable "
                           "GGUF header (%s) — it is not a model "
                           "Wren can load, so nothing changed."
                           % path), None
        # The launch verdict (V32): magic and counts are not
        # enough — the whole header, the tail and the
        # fingerprint decide, exactly as the launch decides, so
        # a pick that passes here can never be refused at
        # launch for the file itself.
        try:
            from tools import runner as _runner
            problem = _runner.check_model_file(p)
        except Exception:
            problem = None
        if problem is not None:
            return False, (problem + " Nothing changed."), None
        # A file that is not a chat brain at all (the memory
        # helper, the vision projector) is refused as what it
        # IS — before the size floor, so a small helper is
        # named, not dismissed as "too small to be a model".
        refusal = non_brain_refusal(p.name)
        if refusal is not None:
            return False, (refusal["error"] + " Nothing changed."), None
        size = p.stat().st_size
        gb = round(size / 1024 ** 3, 2)
        if gb < _MIN_OFF_CHAIN_GB:
            return False, ("That file is only %.2f GB — too small "
                           "to be a model, so nothing changed."
                           % gb), None
        return True, "", {"path": str(p), "bytes": size, "gb": gb,
                          "header": hdr}
    except Exception as e:
        return False, ("That file could not be checked (%s) — "
                       "nothing changed." % e.__class__.__name__), None


def _route_for_path(path, slot_key="brain"):
    """A route-shaped dict for a .gguf file anywhere on disk —
    the same shape tools/brain.py route() returns, so callers
    can use it for the RAM maths and the load path. Tier comes
    from measurement when the file can be measured; when it
    cannot (no readable tensor table), the tier is estimated
    from the file size (Q4_K_M is about 0.6 bytes per
    parameter) and tier_source says so plainly — a smaller
    context is always safe, so the estimate never over-promises
    RAM. Returns None when the file is not a usable model.
    Never raises."""
    try:
        ok, _err, entry = _validate_gguf_path(path)
        if not ok:
            return None
        p = Path(path)
        chain_key = {"brain2": "brain",
                     "brain3": "brain"}.get(slot_key, slot_key)
        chain = brain.CHAINS.get(chain_key, brain.CHAINS["brain"])
        measured = brain.gguf_parameter_count(p)
        ctx_len = None
        ceiling_note = ""
        if measured.get("ok"):
            tier = brain.tier_for_parameters(
                measured["parameters"])
            tier_source = "measured"
            params_b = round(measured["parameters"] / 1e9, 2)
            arch = measured.get("architecture")
            ctx_len = measured.get("context_length")
            if ctx_len:
                tier, _dropped, ceiling_note = (
                    brain.apply_header_ceiling(tier, ctx_len))
                if _dropped:
                    tier_source = "measured+header"
        else:
            # Size estimate: Q4_K_M is about 0.6 bytes per
            # parameter, so the parameter count is roughly the
            # file size divided by 0.6. The tier is a planning
            # number only, and tier_source says so.
            tier = brain.tier_for_parameters(
                entry["bytes"] / 0.6)
            tier_source = "size-estimate"
            params_b = None
            arch = None
        ctx, reserve = brain.BUDGETS[tier]
        stem = p.stem
        result = {
            "task": "chat", "slot": "brain", "model": stem,
            "file": p.name, "tier": tier,
            "tier_source": tier_source,
            "parameters_billions": params_b,
            "architecture": arch,
            "context_length": ctx_len,
            "context": ctx, "output_reserve": reserve,
            "prompt_budget": ctx - reserve,
            "on_disk": entry,
            "fallback_chain": [c[0] for c in chain],
            "status": (f"picked {stem} ({p.name}), tier {tier} "
                       f"— from elsewhere: {path}"),
        }
        if ceiling_note:
            result["status"] += " — " + ceiling_note
        if tier_source == "size-estimate":
            result["status"] += (" — the tier is estimated from "
                                 "the file size, not measured "
                                 "(the file could not be read "
                                 "fully).")
        return result
    except Exception:
        return None


# --- Music / Picture slots -------------------------------------------

MEDIA_SLOTS = ("music", "picture")


def _media_table(slot_key):
    """The variant table for a media slot, or None."""
    if slot_key == "music":
        return music_gen.VARIANTS
    if slot_key == "picture":
        return image_gen.VARIANTS
    return None


def list_media_choices(slot_key, hardware_probe=None):
    """Dropdown values for a Music/Picture slot: "auto" first,
    then the variants this machine can honestly run.

    A machine that fails the hardware gate (CPU features only
    — no AVX2, too few cores) gets only "auto" — the note from
    media_gate_note() says why, instead of offering a choice
    that cannot run. RAM NEVER filters the list (V30): every
    variant is offered on any amount of RAM, and the load is
    attempted — a genuine failure names the numbers.
    """
    table = _media_table(slot_key)
    if table is None:
        return [AUTO]
    probe = (hardware_probe if hardware_probe is not None
             else probe_hardware())
    ok, _reasons = hardware_gate(probe)
    if not ok:
        return [AUTO]
    if slot_key == "picture":
        # Each variant as a folder, then as a single file (V33)
        # — one list, one dropdown, one slot.
        return [AUTO] + image_gen.picture_choice_keys()
    return [AUTO] + list(table)


def media_gate_note(slot_key, hardware_probe=None):
    """The plain-words note for a Music/Picture slot when this
    machine cannot run some or all of the variants; "" when the
    machine can run them all. RAM never produces a refusal
    here (V30) — at most the RAM advice, shown alongside the
    attempt."""
    table = _media_table(slot_key)
    if table is None:
        return ""
    kind = "music" if slot_key == "music" else "picture"
    probe = (hardware_probe if hardware_probe is not None
             else probe_hardware())
    ok, reasons = hardware_gate(probe)
    if not ok:
        return ("This PC cannot run %s models: %s — so the %s pick "
                "stays on auto." % (kind, " ".join(reasons), kind))
    return ram_advice(probe)


def _set_media_path_pick(slot_key, wanted, base=None,
                         hardware_probe=None):
    """Store a browsed Music/Picture pick: a model folder
    anywhere on the PC, not just the models/ variants — and, for
    the Picture slot, a single-file checkpoint (.safetensors /
    .ckpt) anywhere on the PC (V33). The folder or file itself
    is checked (it must look like a complete model for that
    kind), then the hardware gate (CPU features only — RAM never
    refuses a pick, V30). Nothing is downloaded here — the pick
    only says which folder or file to load when one is asked
    for. The stored value is the full path. When RAM is low or
    unmeasured the answer carries a "warning" with the
    plain-words advice; the pick is stored anyway.
    """
    kind = "music" if slot_key == "music" else "picture"
    mod = music_gen if slot_key == "music" else image_gen
    d = Path(wanted).expanduser()
    if not d.is_absolute():
        d = BASE / d
    if (slot_key == "picture" and d.is_file()):
        # Any existing file: the file validator says plainly
        # whether it is a checkpoint (.safetensors/.ckpt) or
        # not — a .txt file gets "is not a picture model
        # file", not "is not a folder".
        ok, error = mod.validate_browsed_file(d)
        if not ok:
            # The validator's error already ends "— nothing changed."
            return {"ok": False, "error": error}
    else:
        ok, _files, error = mod.validate_browsed_dir(d)
        if not ok:
            # The validator's error already ends "— nothing changed."
            return {"ok": False, "error": error}
    probe = (hardware_probe if hardware_probe is not None
             else probe_hardware())
    ok_gate, reasons = hardware_gate(probe)
    if not ok_gate:
        return {"ok": False, "error": (
            "This PC cannot run %s models: %s — so no %s pick is "
            "stored." % (kind, " ".join(reasons), kind))}
    picks = read_picks(base=base)
    picks[slot_key] = str(d)
    try:
        safe_io.atomic_write_json(_picks_path(base=base), picks)
    except Exception as e:
        return {"ok": False, "error": (
            "Could not save that pick (%s) — nothing changed." % e)}
    out = {"ok": True, "pick": str(d)}
    warning = ram_advice(probe)
    if warning:
        out["warning"] = warning
    return out


def _set_media_pick(slot_key, wanted, base=None, hardware_probe=None):
    """Store a Music/Picture pick. Validates the variant key,
    then the hardware gate (CPU features only — RAM never
    refuses a pick, V30). Nothing is downloaded here — the
    pick only says which model to load when one is asked for.
    ``wanted`` can also be a full path to a model folder
    anywhere on the PC (the Browse… button) — see
    _set_media_path_pick. When RAM is low or unmeasured the
    answer carries a "warning" with the plain-words advice;
    the pick is stored anyway."""
    table = _media_table(slot_key)
    kind = "music" if slot_key == "music" else "picture"
    if wanted in ("", AUTO):
        picks = read_picks(base=base)
        picks.pop(slot_key, None)
        try:
            safe_io.atomic_write_json(_picks_path(base=base), picks)
        except Exception as e:
            return {"ok": False, "error": (
                "Could not save that pick (%s) — nothing changed." % e)}
        return {"ok": True, "pick": ""}
    if is_path_pick(wanted):
        return _set_media_path_pick(slot_key, wanted, base,
                                    hardware_probe)
    # The dropdown shows a stored folder pick by its folder
    # name: re-selecting that name keeps the stored folder,
    # never swaps it for a same-named variant.
    current = read_picks(base=base).get(slot_key) or ""
    if is_path_pick(current) and Path(current).name == wanted:
        return {"ok": True, "pick": current}
    # Exact key, or a unique substring of one (the same courtesy
    # as the GGUF slots).
    key = None
    if wanted in table:
        key = wanted
    else:
        matches = [k for k in table if wanted in k]
        if len(matches) == 1:
            key = matches[0]
    if key is None and slot_key == "picture":
        # A single-file key ("sd-turbo-single", V33): the
        # variant list holds the folder keys only; the single
        # form is the same variant, one file — the same slot.
        if image_gen.is_single_file_key(wanted):
            key = wanted
    if key is None:
        offered = (image_gen.picture_choice_keys()
                   if slot_key == "picture" else list(table))
        return {"ok": False, "error": (
            "%r is not a %s model I know. The %s models are: %s."
            % (wanted, kind, kind, ", ".join(offered)))}
    info = table[key] if key in table else image_gen.variant_for_pick(key)
    probe = (hardware_probe if hardware_probe is not None
             else probe_hardware())
    ok, reasons = hardware_gate(probe)
    if not ok:
        return {"ok": False, "error": (
            "This PC cannot run %s models: %s — so no %s pick is "
            "stored." % (kind, " ".join(reasons), kind))}
    picks = read_picks(base=base)
    picks[slot_key] = key
    try:
        safe_io.atomic_write_json(_picks_path(base=base), picks)
    except Exception as e:
        return {"ok": False, "error": (
            "Could not save that pick (%s) — nothing changed." % e)}
    out = {"ok": True, "pick": key}
    warning = ram_advice(probe)
    if warning:
        out["warning"] = warning
    return out


def _chain_entry_for_file(filename):
    """(chain key, size_gb, tier) for a file that is in a
    known chain, or None when no chain lists it."""
    for chain_key, chain in brain.CHAINS.items():
        for key, name, size_gb, tier in chain:
            if name == filename:
                return key, size_gb, tier
    return None


def _route_for_file(filename, models_dir=None):
    """A route-shaped dict for any GGUF file on disk — the
    same shape tools/brain.py route() returns, so callers
    can use it for the RAM maths and the load path. Tier
    comes from the chain when the file is in one, else from
    the file's own measured parameter count (with the header
    context ceiling applied, as route() does). Returns None
    when the file is not on disk, has a bad header, is too
    small to be a model, or cannot be measured. Never
    raises."""
    try:
        found = brain.scan_models(models_dir) or {}
        entry = found.get(filename)
        if not entry or not entry.get("header", {}).get("ok"):
            return None
        chain_entry = _chain_entry_for_file(filename)
        if chain_entry is not None:
            key, size_gb, tier = chain_entry
            # The launch verdict decides (V32, RAM sweep): the
            # old half-size floor let a 55% file with a sound
            # header route and die in the server, while a 45%
            # file with a sound header never got tried. The
            # header, tail and fingerprint decide now — the same
            # verdict the launch uses, so a route and a launch
            # can never disagree about a file.
            try:
                from tools import runner as _runner
                verdict = _runner.check_model_file(entry["path"])
            except Exception as e:
                # The check itself could not run — say so
                # plainly instead of silently treating the file
                # as unusable (a verdict of "bad file" is the
                # normal no-pick below, and stays silent).
                print("I could not verify %s (%s) — no route for "
                      "it, so the next model in the chain is used."
                      % (filename, e))
                return None
            if verdict is not None:
                return None
            # Tier from MEASUREMENT, not the filename — as
            # route() does: a differently-sized file under the
            # same name re-tiers instead of inheriting the
            # chain's tier. When the table cannot be parsed,
            # the chain tier stands.
            measured = brain.gguf_parameter_count(entry["path"])
            if measured.get("ok"):
                tier = brain.tier_for_parameters(
                    measured["parameters"])
                tier_source = "measured"
            else:
                tier_source = "chain"
        else:
            if entry["gb"] < _MIN_OFF_CHAIN_GB:
                return None
            key = filename
            size_gb = entry["gb"]
            measured = brain.gguf_parameter_count(entry["path"])
            if not measured.get("ok"):
                return None
            tier = brain.tier_for_parameters(
                measured["parameters"])
            tier_source = "measured"
        ctx, reserve = brain.BUDGETS[tier]
        ctx_len = None
        ceiling_note = ""
        # The header was already measured above — reusing it
        # instead of reading the file a second time.
        try:
            if measured.get("ok"):
                ctx_len = measured.get("context_length")
                if ctx_len:
                    tier, _dropped, ceiling_note = (
                        brain.apply_header_ceiling(tier, ctx_len))
                    if _dropped:
                        tier_source = tier_source + "+header"
                    ctx, reserve = brain.BUDGETS[tier]
        except Exception:
            pass
        result = {
            "task": "chat", "slot": "brain", "model": key,
            "file": filename, "tier": tier,
            "tier_source": tier_source,
            "parameters_billions": None,
            "architecture": None,
            "context_length": ctx_len,
            "context": ctx, "output_reserve": reserve,
            "prompt_budget": ctx - reserve,
            "on_disk": entry,
            "fallback_chain": [c[0] for c in brain.CHAINS["brain"]],
            "status": (f"picked {key} ({filename}), tier {tier}"),
        }
        if ceiling_note:
            result["status"] += " — " + ceiling_note
        return result
    except Exception:
        return None


def picked_route(slot_key, models_dir=None):
    """The route for a slot's stored pick, or None when the
    slot is on auto or the pick cannot be used (file gone,
    bad header, too small, unmeasurable). A path pick (a file
    browsed from anywhere on the PC) is routed from the file
    itself, not from models/. For Vision the route carries
    the mmproj, with route()'s warning when it is missing —
    for a browsed vision file the projector is looked for
    beside the file first, then in models/. Never raises."""
    try:
        if slot_key not in _GGUF_SLOT_KEYS + ("brain2", "brain3"):
            return None
        pick = get_pick(slot_key, models_dir=models_dir)
        if not pick:
            return None
        # A stored pick of a file that is not a brain (the
        # memory helper, a projector) is no pick at all — the
        # slot falls back to its chain, as if it were on auto.
        # (The picker no longer offers these, but a pick
        # stored before V31 must still fall through cleanly.)
        if _non_brain_reason(Path(pick).name) is not None:
            return None
        if is_path_pick(pick):
            route = _route_for_path(pick, slot_key)
        else:
            route = _route_for_file(pick, models_dir)
        if route is None:
            return None
        # Brains 2 and 3 are extra instances of the brain slot —
        # the route shape carries slot "brain" for them.
        route["slot"] = ("brain" if slot_key in ("brain2", "brain3")
                         else slot_key)
        route["task"] = {"brain": "chat", "coder": "code",
                         "security": "security", "vision": "vision",
                         "reasoner": "reason"}.get(route["slot"], "chat")
        if slot_key == "vision":
            if is_path_pick(pick):
                mmproj = _vision_mmproj_for_path(pick, models_dir)
            else:
                key = _chain_entry_for_file(pick)
                model_key = key[0] if key else None
                mmproj = brain.vision_mmproj(models_dir, model_key)
            route["mmproj"] = mmproj
            if mmproj:
                route["status"] += f", mmproj present: {mmproj}"
            else:
                route["status"] += (" — WARNING: mmproj not found "
                                    "in models/ — this model cannot "
                                    "see without its vision "
                                    "projector file (see MODEL_GUIDE "
                                    "§8).")
        return route
    except Exception:
        return None


def _runner_refusal(slot_key, filename, models_dir=None, base=None):
    """The plain reason a pick cannot run on the recorded
    runner, or None when the runner is fine with it. Vision
    on a GPT4All install is the refusal: GPT4All cannot see
    images. A Vision pick of a file no vision chain knows
    is also refused — it is not a vision model, so it could
    never see. Anything else runs on either runner."""
    if slot_key != "vision":
        return None
    root = _tree_base(models_dir, base)
    if runner_choice.chosen_runner(root) == "gpt4all":
        return ("Vision needs the llama runner — this install "
                "uses GPT4All, and GPT4All cannot see images "
                "(there is no vision projector for it). Switch "
                "the runner to llama to use Vision.")
    if is_path_pick(filename):
        # A browsed vision file: the chain table cannot know
        # it, so the architecture decides. A file whose
        # architecture cannot be measured is accepted only
        # when its mmproj is findable — a non-vision file has
        # no Qwen-VL projector beside it, so the mmproj check
        # does the work the chain did for models/ files.
        measured = brain.gguf_parameter_count(filename)
        arch = (measured.get("architecture")
                if measured.get("ok") else None)
        if arch is not None and arch not in _VISION_ARCH_KEYS:
            return ("That file is not a vision model (its "
                    "architecture is %s) — Vision needs a "
                    "Qwen-VL model with its mmproj (vision "
                    "projector). Pick one of the vision models, "
                    "or leave Vision on auto." % arch)
        mmproj = _vision_mmproj_for_path(filename, models_dir)
        if not mmproj:
            return (f"That vision model needs its mmproj (vision "
                    f"projector) beside it or in models/ — this "
                    f"model cannot see without it. Add the "
                    f"mmproj file, or pick another model.")
        return None
    entry = _chain_entry_for_file(filename)
    if entry is None or entry[0] not in ("qwen25vl-7b",
                                         "qwen2vl-7b"):
        return ("That file is not a vision model — Vision needs "
                "a Qwen-VL model with its mmproj (vision "
                "projector). Pick one of the vision models, or "
                "leave Vision on auto.")
    mmproj = brain.vision_mmproj(models_dir, entry[0])
    if not mmproj:
        return (f"Routed to {entry[0]} but its mmproj (vision "
                f"projector) is not in models/ — this model "
                f"cannot see without it. Add the mmproj file, "
                f"or pick another model.")
    return None


def _trained_export_path_for_name(name, models_dir=None, base=None):
    """The full path of the live exported brain when ``name``
    is its file name, else None. The export lives in
    self/ml_adapters/, not models/, so the picker lists it
    by name (list_choices) and set_pick() stores the path.
    Only the live export resolves — an older export's name
    does not. Never raises."""
    try:
        from tools import ml_export as _export
        trained = _export.active_exported_brain(
            base=_tree_base(models_dir, base))
        if not trained:
            return None
        path = trained.get("path", "")
        if path and Path(path).name == name:
            return path
    except Exception:
        pass
    return None


def set_pick(slot_key, name, models_dir=None, base=None,
             hardware_probe=None):
    """Store the owner's pick for one slot, durably, in
    self/model_picks.json. Other picks are kept as they are.

    ``name`` is a model file name (or a unique part of one);
    "" or "auto" clears the pick, so the usual chain is used
    instead. A name that matches no file on disk is refused
    plainly and nothing changes; a Vision pick that cannot
    run on the recorded runner is refused plainly too (see
    _runner_refusal). ``name`` can also be a full path to a
    .gguf file anywhere on the PC (the Browse… button): the
    file itself is checked, and the full path is stored.
    Re-selecting the shown file name of a stored path pick
    (the dropdown shows the name, not the path) keeps the
    stored path — it never silently swaps the pick to a
    same-named file in models/. For the Music/Picture slots
    ``name`` is a variant key, or a full path to a model
    folder anywhere on the PC; the pick is refused when this
    PC cannot honestly run that variant or folder (see
    _set_media_pick). Returns {"ok": True, "pick": stored}
    or {"ok": False, "error": reason}. Never raises."""
    if slot_key not in PICKABLE_KEYS:
        return {"ok": False, "error": (
            f"There is no pickable slot called {slot_key!r} — "
            f"the pickable slots are: "
            f"{', '.join(PICKABLE_KEYS)}.")}
    if slot_key in MEDIA_SLOTS:
        return _set_media_pick(slot_key, (name or "").strip(),
                               base=base, hardware_probe=hardware_probe)
    wanted = (name or "").strip()
    stored = ""
    if wanted and wanted.lower() != AUTO:
        if is_path_pick(wanted):
            # A browsed file from anywhere on the PC: check
            # the file itself, not the models/ listing. The
            # stored value is the full path as given (the
            # file picker always returns an absolute one; a
            # relative one is resolved against the tree).
            p = Path(wanted)
            if not p.is_absolute():
                p = BASE / p
            wanted = str(p)
            ok, error, _entry = _validate_gguf_path(wanted)
            if not ok:
                return {"ok": False, "error": error}
            stored = wanted
            refusal = non_brain_refusal(Path(stored).name)
            if refusal is not None:
                return refusal
            refusal = _runner_refusal(slot_key, stored,
                                      models_dir, base)
            if refusal is not None:
                return {"ok": False, "error": refusal}
        else:
            # The dropdown shows a stored path pick by its
            # file name: re-selecting that name keeps the
            # stored path, never swaps it for a same-named
            # file in models/.
            current = get_pick(slot_key, models_dir, base)
            if (is_path_pick(current)
                    and Path(current).name == wanted):
                refusal = non_brain_refusal(Path(current).name)
                if refusal is not None:
                    return refusal
                return {"ok": True, "pick": current}
            try:
                candidates = brain.scan_models(models_dir) or {}
            except Exception:
                candidates = {}
            names = sorted(candidates)
            if wanted in names:
                stored = wanted
            else:
                # The trained brain (Nov 23): listed by name
                # (list_choices) but stored by path — its file
                # lives in self/ml_adapters/, not models/, so
                # it is never in the scan above.
                trained_path = _trained_export_path_for_name(
                    wanted, models_dir, base)
                if trained_path is not None:
                    stored = trained_path
                else:
                    matches = [c for c in names if wanted in c]
                    if len(matches) == 1:
                        stored = matches[0]
                    elif len(matches) > 1:
                        return {"ok": False, "error": (
                            f"{wanted!r} matches more than one model on "
                            f"disk ({', '.join(matches)}) — pick one "
                            f"file name.")}
                    else:
                        return {"ok": False, "error": (
                            f"There is no model file called {wanted!r} "
                            f"in models/ — nothing changed.")}
            refusal = non_brain_refusal(stored)
            if refusal is not None:
                return refusal
            refusal = _runner_refusal(slot_key, stored,
                                      models_dir, base)
            if refusal is not None:
                return {"ok": False, "error": refusal}
    root = _tree_base(models_dir, base)
    try:
        picks = read_picks(models_dir, base)
        if stored:
            picks[slot_key] = stored
        else:
            picks.pop(slot_key, None)
        safe_io.atomic_write_json(_picks_path(models_dir, base),
                                  picks)
    except Exception as e:
        return {"ok": False, "error": (
            "Could not save that pick (%s) — nothing changed."
            % e)}
    return {"ok": True, "pick": stored}


def _media_pick_status(slot_key, label, pick):
    """The plain-words row for a Music/Picture slot: the default
    when nothing is picked, the pick's name/repo/size/RAM floor
    when one is stored, and a plain fallback line when the stored
    pick is not a known variant any more."""
    table = _media_table(slot_key)
    kind = "music" if slot_key == "music" else "picture"
    default = (music_gen.DEFAULT_VARIANT if slot_key == "music"
               else image_gen.DEFAULT_VARIANT)
    if not pick:
        info = table[default]
        return {"slot": slot_key, "label": label, "pick": "",
                "file": None, "route": None,
                "detail": ("auto — %s (the default, about %.1f GB "
                           "— you download this yourself)."
                           % (info["plain_name"],
                              info["size_approx_bytes"] / 1024 ** 3))}
    info = table.get(pick)
    if info is None:
        if is_path_pick(pick):
            mod = music_gen if slot_key == "music" else image_gen
            d = Path(pick)
            if d.is_dir():
                size_gb = mod.dir_size_bytes(d) / 1024 ** 3
                return {"slot": slot_key, "label": label,
                        "pick": pick, "file": None, "route": None,
                        "detail": ("your pick: %s (from elsewhere: "
                                   "%s — about %.1f GB)."
                                   % (d.name, pick, size_gb))}
            if d.is_file():
                # A single-file checkpoint browsed to from
                # anywhere on the PC (V33): name the file and
                # its form, plainly.
                size_gb = d.stat().st_size / 1024 ** 3
                return {"slot": slot_key, "label": label,
                        "pick": pick, "file": None, "route": None,
                        "detail": ("your pick: %s (single file, from "
                                   "elsewhere: %s — about %.1f GB)."
                                   % (d.name, pick, size_gb))}
            return {"slot": slot_key, "label": label, "pick": pick,
                    "file": None, "route": None,
                    "detail": ("Your %s pick %s is not there any "
                               "more — the default is used instead."
                               % (kind, pick))}
        if slot_key == "picture":
            # A variant's single-file key ("sd-turbo-single",
            # V33): the same variant, one file — say which form.
            single_info = image_gen.variant_for_pick(pick)
            if single_info is not None:
                return {"slot": slot_key, "label": label,
                        "pick": pick, "file": None, "route": None,
                        "detail": ("your pick: %s (single file, "
                                   "about %.1f GB — you download "
                                   "this yourself)."
                                   % (single_info["plain_name"],
                                      single_info["size_approx_bytes"]
                                      / 1024 ** 3))}
        return {"slot": slot_key, "label": label, "pick": pick,
                "file": None, "route": None,
                "detail": ("Your %s pick %r is not a %s model I know — "
                           "the default is used instead."
                           % (kind, pick, kind))}
    return {"slot": slot_key, "label": label, "pick": pick,
            "file": None, "route": None,
            "detail": ("your pick: %s (about %.1f GB — you "
                       "download this yourself)."
                       % (info["plain_name"],
                          info["size_approx_bytes"] / 1024 ** 3))}


def pick_status(slot_key, models_dir=None, base=None):
    """One slot's pick in plain words: {"slot", "label",
    "pick", "file", "route", "detail"}. "auto" when no pick
    is stored; a stored pick whose file is gone says so and
    the detail names the chain fallback that is used
    instead. Never raises."""
    label = next((r["label"] for r in PICKER_ROWS
                  if r["key"] == slot_key), slot_key)
    try:
        pick = get_pick(slot_key, models_dir, base)
        if slot_key in MEDIA_SLOTS:
            return _media_pick_status(slot_key, label, pick)
        if not pick:
            return {"slot": slot_key, "label": label, "pick": "",
                    "file": None, "route": None,
                    "detail": "auto — the usual fallback chain."}
        non_brain = _non_brain_reason(
            Path(pick).name if is_path_pick(pick) else pick)
        if non_brain is not None:
            return {"slot": slot_key, "label": label, "pick": pick,
                    "file": None, "route": None,
                    "detail": (non_brain + " The usual chain is "
                               "used instead — set the slot back "
                               "to auto.")}
        route = picked_route(slot_key, models_dir)
        if route is not None:
            if is_path_pick(pick):
                detail = ("your pick: %s (from elsewhere: %s)."
                          % (Path(pick).name, pick))
            else:
                detail = f"your pick: {pick}."
            return {"slot": slot_key, "label": label, "pick": pick,
                    "file": pick, "route": route,
                    "detail": detail}
        if is_path_pick(pick):
            detail = (f"your pick {pick} is not there any more — "
                      f"the usual chain is used instead. Pick "
                      f"another model, or set it back to auto.")
        else:
            detail = (f"your pick {pick} is not on disk (or "
                      f"could not be read) — the usual chain "
                      f"is used instead. Pick another model, "
                      f"or set it back to auto.")
        return {"slot": slot_key, "label": label, "pick": pick,
                "file": None, "route": None,
                "detail": detail}
    except Exception as e:
        return {"slot": slot_key, "label": label, "pick": "",
                "file": None, "route": None,
                "detail": ("The pick could not be checked "
                           f"({e.__class__.__name__}) — auto is "
                           f"used instead.")}


def _brain1_route(models_dir=None):
    """Brain 1's route: its pick when set, else the chain."""
    route = picked_route("brain", models_dir)
    if route is not None:
        return route
    try:
        return brain.route("chat", models_dir)
    except Exception:
        return {"model": None, "file": None, "on_disk": {},
                "context": None}


def _brain2_route(models_dir=None, brain1_file=None):
    """Brain 2's route: its pick when set, else the critic
    pick (the first different model). A critic that is the
    same file as Brain 1 is no second brain at all — the
    pass re-reads the same model, and that is reported as
    such, not counted as a second brain. Returns None when
    there is no second model."""
    route = picked_route("brain2", models_dir)
    if route is not None:
        return route
    try:
        pick = brain.pick_critic("chat", models_dir)
    except Exception:
        return None
    if pick.get("weak_check"):
        return None
    critic = pick.get("critic") or {}
    if not critic.get("model") or not critic.get("file"):
        return None
    # brain1_file is Brain 1's identity (its on-disk path, or
    # its file name): the same file by another name is still
    # the same model, and two different files that merely
    # share a name are not.
    if brain1_file and (_route_identity(critic) == brain1_file
                        or critic.get("file") == brain1_file):
        return None
    return critic


def _brain3_route(models_dir=None, used_files=()):
    """Brain 3's route: its pick when set, else the first
    brain-chain model on disk that Brains 1 and 2 are not
    already using. Returns None when there is no third
    model."""
    route = picked_route("brain3", models_dir)
    if route is not None:
        return route
    try:
        found = brain.scan_models(models_dir) or {}
    except Exception:
        return None
    used = set(used_files or ())
    for _key, filename, _size, _tier in brain.CHAINS["brain"]:
        if filename not in found:
            continue
        # used_files holds identities (on-disk paths): the
        # candidate's own path decides, not its bare name — a
        # models/ file that shares a name with a browsed file
        # elsewhere is a different file.
        if found[filename]["path"] in used:
            continue
        route = _route_for_file(filename, models_dir)
        if route is not None:
            return route
    return None


def brains_status(models_dir=None, base=None, ram_gb=None):
    """The three-brain RAM shape, in one place. Returns
    {"brains", "mode", "total_gb", "ram_gb", "reason"} —
    mode is "together" only when every resolved brain's
    estimated resident cost plus the system headroom fits
    in measured RAM; anything else is "sequential" (one at
    a time) with the plain reason why. A duplicate pick
    (two brains on the same file) counts once. Never
    raises."""
    try:
        brain1 = _brain1_route(models_dir)
        brain2 = _brain2_route(
            models_dir, _route_identity(brain1) if brain1 else None)
        used = [_route_identity(r) for r in (brain1, brain2)
                if r and r.get("file")]
        brain3 = _brain3_route(models_dir, used)
        resolved = [r for r in (brain1, brain2, brain3)
                    if r and r.get("model") and r.get("file")]
        seen = set()
        distinct = []
        for route in resolved:
            identity = _route_identity(route)
            if identity in seen:
                continue
            seen.add(identity)
            distinct.append(route)
        brains = []
        for slot, route in (("brain", brain1), ("brain2", brain2),
                            ("brain3", brain3)):
            label = next((r["label"] for r in PICKER_ROWS
                          if r["key"] == slot), slot)
            pick = get_pick(slot, models_dir, base)
            cost = None
            if route and route.get("model") and route.get("file"):
                try:
                    cost = brain.resident_cost_gb(
                        route["on_disk"]["gb"], route["context"])
                except Exception:
                    cost = None
            brains.append({"slot": slot, "label": label,
                           "pick": pick,
                           "file": (route or {}).get("file"),
                           "route": route, "estimated_gb": cost})
        if ram_gb is None:
            try:
                ram_gb = brain.system_ram_gb()
            except Exception:
                ram_gb = None
        if len(distinct) < 2:
            return {"brains": brains, "mode": "sequential",
                    "total_gb": None, "ram_gb": ram_gb,
                    "reason": ("only one brain is picked (or on "
                               "disk) — the brains run one at a "
                               "time. Pick a second and third brain "
                               "to run more than one.")}
        # Only distinct files count — a duplicate pick (two
        # brains on the same file) is one resident model, not
        # two, so its cost is counted once.
        total = round(sum(
            brain.resident_cost_gb(r["on_disk"]["gb"],
                                   r["context"])
            for r in distinct)
            + brain.SYSTEM_HEADROOM_GB, 2)
        if ram_gb is None:
            return {"brains": brains, "mode": "sequential",
                    "total_gb": total, "ram_gb": None,
                    "reason": ("RAM could not be measured — "
                               "sequential is the safe choice, so "
                               "nothing is loaded that might not "
                               "fit. The brains run one at a time.")}
        if total <= ram_gb:
            return {"brains": brains, "mode": "together",
                    "total_gb": total, "ram_gb": round(ram_gb, 2),
                    "reason": (f"estimated {total} GB for all "
                               f"{len(distinct)} brains plus "
                               f"{brain.SYSTEM_HEADROOM_GB} GB "
                               f"headroom fits in "
                               f"{round(ram_gb, 2)} GB measured RAM "
                               f"— the brains can run together.")}
        return {"brains": brains, "mode": "sequential",
                "total_gb": total, "ram_gb": round(ram_gb, 2),
                "reason": (f"estimated {total} GB for all "
                           f"{len(distinct)} brains plus "
                           f"{brain.SYSTEM_HEADROOM_GB} GB headroom "
                           f"does not fit in {round(ram_gb, 2)} GB "
                           f"measured RAM — the brains run one at "
                           f"a time instead. Pick smaller models "
                           f"to run more of them together.")}
    except Exception as e:
        return {"brains": [], "mode": "sequential",
                "total_gb": None, "ram_gb": None,
                "reason": ("The three-brain shape could not be "
                           f"checked ({e.__class__.__name__}) — "
                           f"the brains run one at a time.")}


# --- Startup load (V19) --------------------------------------------
# Picks already survive a restart (they live in
# self/model_picks.json) — what startup_load() adds is loading
# them back, so the owner never re-picks or re-loads after a
# restart. A model cannot stay in memory through a shutdown
# (memory clears when the program closes), so what survives is
# the pick, and startup loads it back.

def _load_route_at_startup(route, models_dir=None, base=None):
    """Start the server for one resolved brain route and hold
    it (llama-server, or a GPT4All instance when GPT4All is
    the installed runner). A model already held is a no-op
    that says so. Returns {"ok": bool, "detail"/"error": str,
    "already": bool}. Never raises."""
    try:
        path = (route or {}).get("on_disk", {}).get("path")
        if not path:
            return {"ok": False,
                    "error": "that brain has no model file to load."}
        name = (route or {}).get("model") or Path(path).name
        from tools import runner
        for entry in runner.active_servers():
            if entry.get("model") == str(path):
                return {"ok": True, "already": True,
                        "detail": "%s is already loaded." % name}
        if brain.local_runner(models_dir) == "gpt4all":
            from tools import gpt4all_backend
            for entry in gpt4all_backend.active_models():
                if entry.get("model") == str(path):
                    return {"ok": True, "already": True,
                            "detail": "%s is already loaded." % name}
            loaded = gpt4all_backend.load(Path(path))
            if not loaded["ok"]:
                return {"ok": False, "error": loaded["error"]}
            return {"ok": True,
                    "detail": "%s loaded — held by GPT4All." % name}
        mmproj = None
        routed = (route or {}).get("mmproj")
        if (routed and Path(routed).is_absolute()
                and Path(routed).is_file()):
            mmproj = Path(routed)
        started = runner.start_server(Path(path), route["context"],
                                      mmproj=mmproj)
        if not started["ok"]:
            return {"ok": False, "error": started["error"]}
        return {"ok": True,
                "detail": "%s loaded — server running on port %s."
                          % (name, started["port"])}
    except Exception as e:
        return {"ok": False,
                "error": ("that brain could not be loaded (%s)."
                          % e.__class__.__name__)}


def startup_load(models_dir=None, base=None, ram_gb=None,
                 loader=None, switches=None):
    """Load the stored brain picks back at startup, so the
    owner never re-picks or re-loads after a restart.

    The main brain (Brain 1) loads first. The other two brains
    load with it only when brains_status() says they fit
    together — otherwise they stay picked-but-not-loaded until
    needed, and the report says so. A stored pick whose file
    has moved or been deleted is a plain note naming it (the
    usual chain is used instead, as route() already does) —
    never a crash, never a block on starting. Master OFF or
    Master OFF means nothing is loaded at startup.
    Music/Picture picks are NOT pre-loaded here: those engines
    resolve the stored path on next use, as they already do —
    pre-loading them would hold gigabytes for a tune or
    picture nobody has asked for yet.

    ``loader`` is a test hook: a callable taking a route dict
    and returning {"ok": bool, "detail"/"error": str,
    "already": bool}. With no loader the real runner loads.
    ``switches`` is a test hook: a switches dict; with none,
    self/switches.json is read.

    Returns {"loaded": [...], "waiting": [...], "notes": [...],
    "mode": ..., "reason": ...}: loaded/waiting entries are
    {"slot", "label", "file", "detail"/"reason"}. Never raises.
    """
    try:
        if switches is None:
            try:
                root = _tree_base(models_dir, base)
                switches = json.loads(
                    (root / "self" / "switches.json").read_text(
                        encoding="utf-8"))
                if not isinstance(switches, dict):
                    switches = {}
            except Exception:
                switches = {}
        if not switches.get("master", True):
            return {"loaded": [], "waiting": [],
                    "mode": "sequential",
                    "reason": "Master switch is OFF.",
                    "notes": ["Master switch is OFF — nothing is " "loaded at startup. Turn the Master switch on in the Switches tab."]}
        status = brains_status(models_dir, base, ram_gb=ram_gb)
        mode = status["mode"]
        load = (loader if loader is not None
                else (lambda r: _load_route_at_startup(
                    r, models_dir, base)))
        loaded, waiting, notes = [], [], []
        brains = {b["slot"]: b for b in status["brains"]}
        # The graphics-card placement for startup: the same
        # VRAM gate the scheduler uses, applied to the three
        # stored picks up front, so each model starts on the
        # right binary (card or CPU) and the VRAM is shared
        # out between them instead of first-come-first-served.
        # No card, no pick, or no card binary means every
        # model CPU, exactly as before.
        try:
            from tools import gpu as _gpu
            from tools import runner as _runner
            _costs = []
            _seen = set()
            for _slot in ("brain", "brain2", "brain3"):
                _entry = brains.get(_slot)
                _route = (_entry or {}).get("route") or {}
                _identity = _route_identity(_route)
                if not _identity or _identity in _seen:
                    continue
                _seen.add(_identity)
                _cost = None
                try:
                    _cost = brain.resident_cost_gb(
                        _route["on_disk"]["gb"], _route["context"])
                except Exception:
                    _cost = None
                _costs.append({
                    "identity": _identity, "cost_gb": _cost,
                    "path": ((_route.get("on_disk") or {}).get("path")
                             or _route.get("file"))})
            _placed = _gpu.place_models(_costs, base=base)
            for _c in _costs:
                if _c.get("path"):
                    _runner.set_model_device(
                        _c["path"],
                        _placed["devices"].get(_c["identity"],
                                               "cpu"))
        except Exception:
            pass
        # A stored pick whose file is gone: name it plainly.
        # (The route already fell back to the chain, so the
        # brain still loads — the note is the honest part.)
        for slot in ("brain", "brain2", "brain3"):
            entry = brains.get(slot)
            if not entry:
                continue
            pick = entry.get("pick") or ""
            if not pick:
                continue
            route = entry.get("route") or {}
            if is_path_pick(pick):
                stale = (route.get("on_disk", {}).get("path")
                         != pick)
            else:
                stale = route.get("file") != pick
            if stale:
                notes.append(
                    "Your %s pick %s is not there any more — "
                    "the usual model is used instead."
                    % (entry["label"], pick))
        seen = set()
        for slot in ("brain", "brain2", "brain3"):
            entry = brains.get(slot)
            if (not entry or not entry.get("route")
                    or not entry["route"].get("model")):
                continue
            if slot != "brain" and mode != "together":
                waiting.append(
                    {"slot": slot, "label": entry["label"],
                     "file": entry.get("file"),
                     "reason": ("picked but not loaded yet — the "
                                "brains run one at a time on this "
                                "PC, so it loads when it is "
                                "needed.")})
                continue
            identity = _route_identity(entry["route"])
            if identity in seen:
                waiting.append(
                    {"slot": slot, "label": entry["label"],
                     "file": entry.get("file"),
                     "reason": ("the same model as another brain "
                                "— already loaded once, not "
                                "twice.")})
                continue
            seen.add(identity)
            try:
                result = load(entry["route"])
            except Exception as e:
                result = {"ok": False,
                          "error": ("that brain could not be "
                                    "loaded (%s)."
                                    % e.__class__.__name__)}
            if isinstance(result, dict) and result.get("ok"):
                loaded.append(
                    {"slot": slot, "label": entry["label"],
                     "file": entry.get("file"),
                     "detail": (result.get("detail")
                                or "%s loaded." % entry["label"])})
            else:
                err = ((result or {}).get("error")
                       if isinstance(result, dict)
                       else "could not be loaded")
                notes.append(
                    "%s could not be loaded at startup (%s) — it "
                    "is still picked, and will load when it is "
                    "needed." % (entry["label"], err))
                waiting.append(
                    {"slot": slot, "label": entry["label"],
                     "file": entry.get("file"), "reason": err})
        return {"loaded": loaded, "waiting": waiting,
                "notes": notes, "mode": mode,
                "reason": status["reason"]}
    except Exception as e:
        return {"loaded": [], "waiting": [], "mode": "sequential",
                "reason": "",
                "notes": ["The stored model picks could not be "
                          "checked at startup (%s) — nothing is "
                          "loaded yet." % e.__class__.__name__]}
