"""Model slots tree (V5) — one slot per job, each labelled.

The tree is the single view of every model this app can hold:

  1  Main brain        GGUF  (brain chain — general talk, planning)
  2  Music             GEN   (MusicGen-small — short instrumental tunes)
  3  Picture           GEN   (SD 1.5 — a picture from words)
  4  Programming       GGUF  (coder chain — write / fix / review code)
  5  Signal            TOOL  (the SDR + signal tools — no model file)
  6  Security          GGUF  (security chain — lab explanation only)
  7  Vision            GGUF  (vision chain — seeing, needs its mmproj)
  8  Reasoner          GGUF  (reasoner chain — slow, careful derivation)

Slot kinds:
- GGUF: a fallback chain read from tools/brain.py CHAINS — the
  chains are NEVER duplicated or rewritten here. Loading one
  starts its runner and holds it resident: a llama-server
  process (tools/runner.py), or a GPT4All instance when
  GPT4All is the installed runner (tools/gpt4all_backend.py);
  releasing stops it. Vision is the exception: it needs the
  llama runner (GPT4All cannot see images), and loading it on
  a GPT4All install refuses plainly instead of pretending.
- TOOL: plain tools that run on demand (signal = tools/sdr.py +
  tools/signals.py). Nothing resident to hold, nothing to load.
- GEN: a generation runner (tools/music_gen.py / image_gen.py).
  Loading one loads its runner; releasing unloads it. GEN
  runners are their own engines (PyTorch / diffusers) — NOT
  the brain runner — so the llama/GPT4All choice does not
  change them, and the view says so.

Room for more: a new slot is added with register_slot() — one
dict appended to SLOT_DEFS, no rewrite of this module. A slot
whose kind is GGUF, TOOL or GEN works fully from its definition;
a slot registered with a kind this module does not know yet
reports itself plainly as not wired up instead of pretending.

Status values (the same six everywhere, so the CLI tree and the
GUI tree always agree):
  loaded / waiting / missing_model / missing_library /
  not_available_hardware / disabled.
A GGUF slot is "loaded" only while its runner actually holds it
(a running llama-server process, or a loaded GPT4All instance —
tools/runner.py active_servers() / tools/gpt4all_backend.py
active_models()); a model file on disk with no runner holding
it is "waiting". On a weak machine slots swap in and out instead
of all sitting loaded — the status view shows which are loaded
and which are waiting, with the numbers, every time. Estimated
RAM comes from brain.resident_cost_gb() for GGUF slots and from
the runners' ESTIMATED_RESIDENT_GB for GEN slots; it is always
labelled estimated, never measured. Measured RAM comes from
brain.system_ram_gb().

``models_dir``, ``switches_path`` and ``runners`` are test hooks
only (same pattern as tools/voice.py): production passes none.
``runners`` maps "music" / "image" to runner objects, so tests
can inject runners without touching a real model.
"""
import json
from pathlib import Path

from tools import brain
from tools import image_gen
from tools import music_gen
from tools import runner

BASE = Path(__file__).resolve().parent.parent
MODELS_DIR = BASE / "models"
SWITCHES_FILE = BASE / "self" / "switches.json"

# Status values, in one place so the CLI, the GUI and the tests
# can never drift apart.
STATUSES = ("loaded", "waiting", "missing_model", "missing_library",
            "not_available_hardware", "disabled")
KNOWN_KINDS = ("gguf", "tool", "gen")

# GGUF slot key -> representative brain task (brain.route needs a
# task; the task picks the slot's chain).
_GGUF_TASK = {
    "brain": "chat",
    "coder": "code",
    "security": "security",
    "vision": "vision",
    "reasoner": "reason",
}

# One definition per slot. "model_files" is display only for GGUF
# slots (the chain filenames, read live from brain.CHAINS at view
# time — the definition never hard-codes them); for GEN slots it
# is the runner's MODEL_FILES; for TOOL slots it is empty.
SLOT_DEFS = [
    {"number": 1, "key": "brain",
     "label": "Main brain",
     "purpose": "General talk, planning, and project work.",
     "kind": "gguf", "chain": "brain"},
    {"number": 2, "key": "music",
     "label": "Music",
     "purpose": "Short instrumental tunes from words (up to 30 s). "
                "It cannot sing.",
     "kind": "gen", "runner": "music"},
    {"number": 3, "key": "image",
     "label": "Picture",
     "purpose": "A picture from words (SD 1.5, 25 steps).",
     "kind": "gen", "runner": "image"},
    {"number": 4, "key": "coder",
     "label": "Programming",
     "purpose": "Write, fix, and review code and scripts.",
     "kind": "gguf", "chain": "coder"},
    {"number": 5, "key": "signal",
     "label": "Signal",
     "purpose": "Radio and audio signal work — spectrum, peaks, "
                "demodulation — from the SDR and signal tools. "
                "No model file; runs on demand.",
     "kind": "tool", "tool_modules": ("tools/sdr.py", "tools/signals.py")},
    {"number": 6, "key": "security",
     "label": "Security",
     "purpose": "Lab explanation only — reading authorized check "
                "output and writing safe test plans. It authorizes "
                "nothing.",
     "kind": "gguf", "chain": "security"},
    {"number": 7, "key": "vision",
     "label": "Vision",
     "purpose": "Seeing — describing a local picture. Needs its "
                "vision projector file (mmproj) as well as the model.",
     "kind": "gguf", "chain": "vision"},
    {"number": 8, "key": "reasoner",
     "label": "Reasoner",
     "purpose": "Slow, careful work — derive it, show the method, "
                "check the units, give a range.",
     "kind": "gguf", "chain": "reasoner"},
]


def register_slot(definition):
    """Add a slot to the tree without rewriting this module.

    ``definition`` needs number, key, label, purpose and kind.
    Numbers and keys must be unique; kind must be one of
    KNOWN_KINDS (a new kind can be registered, but it reports
    itself as not wired up until its load path is added — it
    never pretends to work). Returns the stored copy. Raises
    ValueError on a bad definition instead of silently adding a
    slot the views cannot render.
    """
    if not isinstance(definition, dict):
        raise ValueError("a slot definition must be a dict")
    for field in ("number", "key", "label", "purpose", "kind"):
        if field not in definition:
            raise ValueError(f"a slot definition needs {field!r}")
    if definition["kind"] not in KNOWN_KINDS:
        raise ValueError(
            f"unknown slot kind {definition['kind']!r} "
            f"(known kinds: {', '.join(KNOWN_KINDS)})")
    for existing in SLOT_DEFS:
        if existing["number"] == definition["number"]:
            raise ValueError(
                f"slot number {definition['number']} is already used "
                f"by {existing['key']!r}")
        if existing["key"] == definition["key"]:
            raise ValueError(
                f"slot key {definition['key']!r} is already used")
    SLOT_DEFS.append(dict(definition))
    return dict(definition)


def find_slot(identifier):
    """Find a slot definition by number (int or digit string) or
    by key. Returns the definition dict, or None."""
    if identifier is None:
        return None
    if isinstance(identifier, str) and identifier.strip().isdigit():
        identifier = int(identifier.strip())
    for definition in SLOT_DEFS:
        if definition["number"] == identifier:
            return definition
        if definition["key"] == identifier:
            return definition
    return None


def _read_switches(switches_path=None):
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _blocked_reason(switches_path=None):
    """Master off blocks every slot, plainly."""
    s = _read_switches(switches_path)
    if not s.get("master", True):
        return "Master switch is OFF — slots are off. Turn the Master switch on in the Switches tab."
    return None


def _gen_runner(definition, runners=None):
    """The runner for a GEN slot: an injected one when given, else
    the process-wide singleton."""
    if runners and definition.get("runner") in runners:
        return runners[definition["runner"]]
    if definition.get("runner") == "music":
        return music_gen.get_music_runner()
    return image_gen.get_image_runner()


def _call_gen(runner_obj, switches_path, method, *args):
    """Call a runner method with ``switches_path`` applied to the
    runner for the duration of the call only, then restored — so
    a caller (tests, the CLI) can point the registry at a test
    switches file without the singleton keeping it afterwards.
    Runners without a switches_path attribute are called as-is."""
    if switches_path is None or not hasattr(runner_obj, "switches_path"):
        return getattr(runner_obj, method)(*args)
    old = runner_obj.switches_path
    try:
        runner_obj.switches_path = switches_path
        return getattr(runner_obj, method)(*args)
    finally:
        runner_obj.switches_path = old


def _gen_estimate_gb(definition):
    if definition.get("runner") == "music":
        return music_gen.ESTIMATED_RESIDENT_GB
    return image_gen.ESTIMATED_RESIDENT_GB


def _gen_status_map(runner_state):
    """Runner state machine -> slot status (the six values). A
    cached failed load ("unavailable") has no slot status of its
    own: it reads as "waiting" and the detail carries the failure,
    so the failure is visible, not hidden."""
    return {
        "loaded": "loaded",
        "not_loaded": "waiting",
        "missing_model": "missing_model",
        "missing_library": "missing_library",
        "not_available_hardware": "not_available_hardware",
        "disabled": "disabled",
        "unavailable": "waiting",
    }.get(runner_state, "waiting")


def _active_server_for(model_path):
    """The runner holding this model file, or None. A model
    counts as loaded only while its runner actually holds it:
    a running llama-server process ({"port", "model"}), or a
    loaded GPT4All instance ({"model", "backend": "gpt4all"}).
    A model file on disk with no runner is not loaded."""
    try:
        for entry in runner.active_servers():
            if entry.get("model") == str(model_path):
                return entry
    except Exception:
        pass
    try:
        from tools import gpt4all_backend
        for entry in gpt4all_backend.active_models():
            if entry.get("model") == str(model_path):
                return entry
    except Exception:
        pass
    return None


def _slot_view(definition, models_dir=None, switches_path=None,
               runners=None):
    """One slot's full view row. Never raises: a slot that cannot
    be checked reports itself as waiting with the reason in its
    detail, instead of breaking the whole tree."""
    blocked = _blocked_reason(switches_path)
    kind = definition.get("kind")
    base = {"number": definition["number"], "key": definition["key"],
            "label": definition["label"],
            "purpose": definition.get("purpose", ""),
            "kind": kind, "model": "", "model_files": [],
            "model_path": None,
            "status": "waiting", "detail": "", "tier": None,
            "estimated_ram_gb": 0.0}
    if blocked is not None:
        base["status"] = "disabled"
        base["detail"] = blocked
        return base
    try:
        if kind == "gguf":
            return _gguf_view(definition, base, models_dir)
        if kind == "tool":
            return _tool_view(definition, base)
        if kind == "gen":
            return _gen_view(definition, base, runners,
                             switches_path=switches_path)
    except Exception as exc:
        base["status"] = "waiting"
        base["detail"] = (f"This slot could not be checked "
                          f"({exc.__class__.__name__}: {exc}) — "
                          f"it is reported as waiting, not as loaded.")
        return base
    base["detail"] = ("This slot kind is not wired up yet — it is "
                      "reported as waiting, not as working.")
    return base


def _gguf_view(definition, base, models_dir=None):
    chain_key = definition["chain"]
    chain = brain.CHAINS[chain_key]
    base["model_files"] = [entry[1] for entry in chain]
    route = brain.route(_GGUF_TASK[chain_key], models_dir)
    if route["model"] is None:
        base["model"] = chain[0][1] + f" (chain of {len(chain)}, none on disk)"
        base["status"] = "missing_model"
        base["detail"] = route["status"]
        return base
    base["model"] = route["file"]
    base["model_path"] = route["on_disk"]["path"]
    base["tier"] = route["tier"]
    base["estimated_ram_gb"] = brain.resident_cost_gb(
        route["on_disk"]["gb"], route["context"])
    if chain_key == "vision":
        from tools import brain as _brain
        if _brain.local_runner(models_dir) == "gpt4all":
            base["status"] = "not_available_hardware"
            base["detail"] = (f"{route['model']} on disk "
                              f"({route['file']}), but this install uses "
                              f"GPT4All, and GPT4All cannot see images "
                              f"— vision needs the llama runner. Switch "
                              f"the runner to llama to load it.")
            return base
    active = _active_server_for(route["on_disk"]["path"])
    if active is not None:
        base["status"] = "loaded"
        if active.get("backend") == "gpt4all":
            base["detail"] = (f"{route['model']} loaded — held by "
                              f"GPT4All.")
        else:
            base["detail"] = (f"{route['model']} loaded — server "
                              f"running on port {active['port']}.")
    else:
        base["status"] = "waiting"
        base["detail"] = (f"{route['model']} on disk ({route['file']}), "
                          f"tier {route['tier']} — not loaded. Load it "
                          f"to hold it resident.")
    if chain_key == "vision" and not route.get("mmproj"):
        base["detail"] += (" WARNING: its mmproj (vision projector) "
                           "is not in models/ — this model cannot see "
                           "without it.")
    return base


def _tool_view(definition, base):
    try:
        from tools import sdr as _sdr
        from tools import signals as _sig
        _ = (_sdr, _sig)
        base["model"] = "no model file — plain tools"
        base["status"] = "loaded"
        base["estimated_ram_gb"] = 0.0
        base["detail"] = ("Signal tools ready — spectrum, peaks, and "
                          "demodulation run on demand, nothing resident "
                          "to hold.")
    except Exception as exc:
        base["model"] = "no model file — plain tools"
        base["status"] = "missing_library"
        base["detail"] = (f"The signal tools could not be loaded "
                          f"({exc.__class__.__name__}: {exc}).")
    return base


def _gen_view(definition, base, runners=None, switches_path=None):
    runner_obj = _gen_runner(definition, runners)
    st = _call_gen(runner_obj, switches_path, "status")
    # What the owner sees is the plain name, never the repo ID
    # ("facebook/musicgen-small" means nothing outside Hugging
    # Face). model_repo stays in the status dict for code.
    base["model"] = st.get("model_name") or st.get("model_repo", "")
    # The file list and the RAM estimate follow the picked variant,
    # not the default: a picked MusicGen-large or SDXL model needs
    # its own files and far more RAM than the default's estimate.
    # A browsed folder is not in any variant table — the runner
    # itself carries its variant info (the measured file list
    # and size), so ask it first; the table is only the fallback
    # for a runner that does not carry one.
    variant = getattr(runner_obj, "variant", None)
    if not isinstance(variant, dict):
        variant_key = st.get("variant")
        variant = None
        if variant_key:
            table = (music_gen.VARIANTS
                     if definition.get("runner") == "music"
                     else image_gen.VARIANTS)
            variant = table.get(variant_key)
    base["model_files"] = list(
        variant["files"] if variant is not None else (
            music_gen.MODEL_FILES if definition.get("runner") == "music"
            else image_gen.MODEL_FILES))
    base["status"] = _gen_status_map(st.get("state"))
    base["detail"] = st.get("detail", "")
    base["detail"] += (" This slot runs on its own engine "
                       "(PyTorch / diffusers), not the brain runner — "
                       "the llama/GPT4All choice does not change it.")
    base["estimated_ram_gb"] = getattr(
        runner_obj, "estimated_resident_gb",
        _gen_estimate_gb(definition))
    return base


def list_slots(models_dir=None, switches_path=None, runners=None):
    """The whole tree: one view row per slot, in number order."""
    return [_slot_view(d, models_dir=models_dir,
                       switches_path=switches_path, runners=runners)
            for d in sorted(SLOT_DEFS, key=lambda d: d["number"])]


def slots_summary(models_dir=None, switches_path=None, runners=None):
    """The tree plus the RAM-honest totals: estimated resident RAM
    for what is loaded now, estimated RAM if every slot were
    loaded, measured system RAM, and which slots are loaded vs
    waiting. Every number is shown every time — a weak machine
    swaps slots in and out, and the view must say so."""
    rows = list_slots(models_dir=models_dir, switches_path=switches_path,
                      runners=runners)
    loaded = [r for r in rows if r["status"] == "loaded"]
    waiting = [r for r in rows if r["status"] != "loaded"]
    try:
        ram_gb = brain.system_ram_gb()
    except Exception:
        ram_gb = None
    return {
        "slots": rows,
        "runner": brain.local_runner(models_dir),
        "loaded": [r["key"] for r in loaded],
        "waiting": [r["key"] for r in waiting],
        "loaded_count": len(loaded),
        "waiting_count": len(waiting),
        "estimated_loaded_gb": round(_distinct_ram_gb(loaded), 2),
        "estimated_all_gb": round(_distinct_ram_gb(rows), 2),
        "system_ram_gb": ram_gb,
        "hardware_tier": brain.hardware_tier()[0],
    }


def _distinct_ram_gb(rows):
    """Estimated resident RAM for a set of rows, counting each
    distinct model file once. Several GGUF slots share one
    file (brain, coder, security and reasoner all route to the
    same 8B when only one file is on disk), and one loaded
    server holds it once — summing per row counted it once per
    slot, so a one-file machine read 31 GB for a single 6 GB
    file (V32, RAM sweep). Other slots count once each. Never
    raises."""
    try:
        seen = set()
        total = 0.0
        for r in rows or []:
            est = r.get("estimated_ram_gb") or 0.0
            if est <= 0:
                continue
            if r.get("model_path"):
                key = ("file", str(r["model_path"]))
            else:
                key = ("slot", r.get("key"))
            if key in seen:
                continue
            seen.add(key)
            total += est
        return total
    except Exception:
        return 0.0


def load_slot(identifier, models_dir=None, switches_path=None,
              runners=None):
    """Load one slot and hold it resident. Returns (ok, detail).

    GGUF: starts its runner (a llama-server, or a GPT4All
    instance when GPT4All is the installed runner; vision
    passes its mmproj and only works on the llama runner).
    GEN: loads its runner. TOOL: nothing to hold — the tools run
    on demand, so loading is a plain no-op that says so.
    A slot that is already loaded says so and does nothing.
    """
    definition = find_slot(identifier)
    if definition is None:
        return False, f"There is no slot called {identifier!r}."
    blocked = _blocked_reason(switches_path)
    if blocked is not None:
        return False, blocked
    kind = definition.get("kind")
    if kind == "tool":
        return True, ("The Signal slot holds no model — its tools run "
                      "on demand, nothing to load.")
    if kind == "gen":
        return _call_gen(_gen_runner(definition, runners),
                         switches_path, "load")
    if kind == "gguf":
        return _load_gguf(definition, models_dir)
    return False, ("This slot kind is not wired up yet — it cannot "
                   "be loaded.")


def _load_gguf(definition, models_dir=None):
    chain_key = definition["chain"]
    route = brain.route(_GGUF_TASK[chain_key], models_dir)
    if route["model"] is None:
        return False, route["status"]
    model_path = Path(route["on_disk"]["path"])
    if _active_server_for(model_path) is not None:
        return True, (f"{route['model']} is already loaded.")
    if chain_key == "vision" and brain.local_runner(models_dir) == "gpt4all":
        return False, ("Vision needs the llama runner — this install "
                       "uses GPT4All, and GPT4All cannot see images "
                       "(there is no vision projector for it). Switch "
                       "the runner to llama to load this slot.")
    mmproj = None
    if chain_key == "vision":
        # The route already knows where its projector is: a
        # browsed vision pick carries the full path, a models/
        # pick carries only the name (joined to models/ as
        # before). Trusting the route is what makes a vision
        # model picked from anywhere actually see.
        routed = route.get("mmproj")
        if routed and Path(routed).is_absolute():
            mmproj = Path(routed)
            if not mmproj.is_file():
                return False, (f"Routed to {route['model']} but its "
                               f"mmproj (vision projector) {routed} "
                               f"is not there any more — this model "
                               f"cannot see without it.")
        else:
            mmproj_name = brain.vision_mmproj(models_dir,
                                              route["model"])
            if not mmproj_name:
                return False, (f"Routed to {route['model']} but its "
                               f"mmproj (vision projector) is not in "
                               f"models/ — this model cannot see "
                               f"without it.")
            d = Path(models_dir) if models_dir else MODELS_DIR
            mmproj = d / mmproj_name
    if brain.local_runner(models_dir) == "gpt4all":
        from tools import gpt4all_backend
        loaded = gpt4all_backend.load(model_path)
        if not loaded["ok"]:
            return False, loaded["error"]
        return True, (f"{route['model']} loaded — held by GPT4All. "
                      f"Release it with: slots release "
                      f"{definition['key']}.")
    started = runner.start_server(model_path, route["context"],
                                  mmproj=mmproj)
    if not started["ok"]:
        return False, started["error"]
    return True, (f"{route['model']} loaded — server running on port "
                  f"{started['port']}. Release it with: slots release "
                  f"{definition['key']}.")


def release_slot(identifier, models_dir=None, switches_path=None,
                 runners=None):
    """Release one slot. Returns (ok, detail).

    GGUF: stops its running server (llama) or releases its
    GPT4All instance. GEN: unloads its runner.
    TOOL: nothing resident — a plain no-op that says so.
    Releasing a slot that is not loaded is not an error.
    """
    definition = find_slot(identifier)
    if definition is None:
        return False, f"There is no slot called {identifier!r}."
    kind = definition.get("kind")
    if kind == "tool":
        return True, ("The Signal slot holds nothing resident — "
                      "nothing to release.")
    if kind == "gen":
        try:
            _call_gen(_gen_runner(definition, runners),
                      switches_path, "release")
        except Exception as e:
            return False, (f"I could not release the "
                           f"{definition['label']} slot ({e}) — "
                           f"its model may still be loaded.")
        return True, (f"The {definition['label']} slot is released — "
                      f"its model is unloaded, the files on disk are "
                      f"untouched.")
    if kind == "gguf":
        return _release_gguf(definition, models_dir)
    return False, ("This slot kind is not wired up yet — there is "
                   "nothing to release.")


def _release_gguf(definition, models_dir=None):
    chain_key = definition["chain"]
    route = brain.route(_GGUF_TASK[chain_key], models_dir)
    if route["model"] is None:
        return True, (f"The {definition['label']} slot has no model "
                      f"on disk — nothing is loaded.")
    active = _active_server_for(route["on_disk"]["path"])
    if active is None:
        return True, (f"{route['model']} is not loaded — nothing to "
                      f"release.")
    if active.get("backend") == "gpt4all":
        from tools import gpt4all_backend
        gpt4all_backend.release_model(route["on_disk"]["path"])
        return True, (f"{route['model']} released — its GPT4All "
                      f"instance is unloaded.")
    runner.stop_server(active["port"])
    return True, (f"{route['model']} released — its server is stopped.")


# Status tokens are for code; what the owner sees is plain
# words — one wording per situation, the same in every slot
# (V30: "missing_model" in one slot and "disabled" in another
# read as the same problem when they are not — a switched-off
# slot says so, a slot with no model says so).
STATUS_WORDS = {
    "loaded": "loaded",
    "waiting": "waiting",
    "missing_model": "no model downloaded yet",
    "missing_library": "libraries missing",
    "not_available_hardware": "cannot run on this PC",
    "disabled": "switched off",
}


def status_words(status):
    """The plain-words form of a slot status token."""
    return STATUS_WORDS.get(status, status)


def format_slots_tree(rows):
    """Plain-text rendering of the tree: number, label, model,
    status, RAM — one line per slot, plus a totals line. Shared
    by the CLI and the GUI so the two can never disagree."""
    lines = ["Model slots — one slot per job:"]
    for row in rows:
        ram = row["estimated_ram_gb"]
        ram_text = (f"{ram:.2f} GB est." if ram else "no resident RAM")
        lines.append(
            f"  {row['number']}. {row['label']} [{row['kind']}] — "
            f"{row['model'] or '(no model)'} — "
            f"{status_words(row['status'])} — "
            f"{ram_text}")
        if row.get("detail"):
            lines.append(f"     {row['detail']}")
    return "\n".join(lines)


def format_slots_summary(summary):
    """The tree plus the RAM-honest line: estimated resident total
    vs measured RAM, and what is loaded vs waiting."""
    text = format_slots_tree(summary["slots"])
    ram = summary["system_ram_gb"]
    ram_text = (f"{ram:.1f} GB of measured RAM" if ram
                else "RAM that could not be measured")
    loaded = ", ".join(summary["loaded"]) or "nothing"
    waiting = ", ".join(summary["waiting"]) or "nothing"
    text += (
        f"\nLoaded now ({summary['loaded_count']}): {loaded} — "
        f"estimated resident RAM {summary['estimated_loaded_gb']:.2f} GB."
        f"\nWaiting ({summary['waiting_count']}): {waiting}."
        f"\nIf every slot were loaded at once: "
        f"{summary['estimated_all_gb']:.2f} GB estimated, against "
        f"{ram_text} (tier {summary['hardware_tier']}). "
        f"On a weak machine slots swap in and out instead of all "
        f"sitting loaded.")
    return text
