"""Which brain runner this install uses — llama or GPT4All.

The installer asks the owner to pick one (Bunny, Nov 13 ~04:31):
"If your CPU doesn't have AVX2 (older computers) you need GPT4All;
on a newer CPU, llama." The pick is written down here, in
self/runner.json — install state, NOT a switch (no new switches
for this). Every brain path reads the record; nothing guesses,
nothing hard-codes llama.

- recommend_runner(): the CPU check (tools/gen_slots) as the
  default answer — the owner still picks.
- read_record() / write_record(): the record itself. A missing
  or corrupt record reads as None, never raises.
- chosen_runner(): the runner to use — the record wins; with no
  record, what is actually installed decides (a llama-server
  binary found first, else an importable GPT4All package), so
  installs from before this record existed keep working
  exactly as they did. None means no runner at all, and the
  brain paths then say so plainly instead of guessing.
- runner_status(): the plain view for `brain status`.

Switching runners later is NOT built into the installer: it
keeps your pick when you re-run it. To switch by hand, install
the other runner, then change "runner" in self/runner.json to
"llama" or "gpt4all" — the record is the only thing the brain
paths read. Deleting the file also works: the next read falls
back to what is actually installed.
"""
import json
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

RUNNERS = ("llama", "gpt4all")
RUNNER_LABELS = {
    "llama": "llama (llama-server)",
    "gpt4all": "GPT4All",
}
RUNNER_FILE = "runner.json"


def _record_path(base=None):
    root = Path(base) if base is not None else BASE
    return root / "self" / RUNNER_FILE


def recommend_runner(probe=None):
    """Which runner this PC wants, from the CPU check.

    Returns (runner, reason): "llama" when AVX2 is confirmed,
    "gpt4all" when it is confirmed absent (older CPUs, like a
    ThinkPad T430), "llama" on ARM64 (the runner is built from
    source there, or fetched as the ARM64 release package on
    Windows), (None, reason) when no runner can be installed
    (a 32-bit machine, or a CPU without even SSSE3) or when
    the CPU check cannot tell — the installer then offers the
    choice with no recommendation, and the owner picks, except
    on a 32-bit or SSSE3-less machine, where there is no valid
    pick and the installer says so plainly instead of asking.
    ``probe`` is a test hook only (a probe_hardware() dict).
    Never raises.
    """
    try:
        from tools import gen_slots
        probe = probe if probe is not None else gen_slots.probe_hardware()
    except Exception:
        return None, ("I could not check this PC's CPU, so there is "
                      "no recommendation — pick the runner that fits "
                      "your computer.")
    if not isinstance(probe, dict):
        return None, ("I could not check this PC's CPU, so there is "
                      "no recommendation — pick the runner that fits "
                      "your computer.")
    if probe.get("is_32bit"):
        return None, ("This is a 32-bit computer (or this Python is "
                      "32-bit) — the runners Wren installs are built "
                      "for 64-bit computers, so no runner can be "
                      "installed here. Wren itself still works (it "
                      "remembers, does its rule jobs, answers from "
                      "rules); it just cannot run a brain model. If "
                      "this computer is 64-bit, install 64-bit "
                      "Python 3.12 and run me again; if the computer "
                      "itself is 32-bit, no runner can run on it.")
    machine = (probe.get("machine") or "").lower()
    system = (probe.get("system") or "").lower()
    if machine in ("arm64", "aarch64"):
        if system == "darwin":
            return "llama", ("This Mac has Apple Silicon — the "
                             "runner is built from source on this "
                             "Mac, and the regular build already "
                             "uses the graphics card (Metal).")
        return "llama", ("This computer runs on ARM64 (a newer ARM "
                         "server, or a 64-bit Raspberry Pi) — the "
                         "runner is built from source on this "
                         "machine, or fetched as the ARM64 release "
                         "package on Windows.")
    if probe.get("has_ssse3") is False:
        return None, ("This PC's CPU has no SSSE3 (computers from "
                      "before about 2006 do not have it) — neither "
                      "runner can run on it. Wren itself still "
                      "works; to run a brain it needs a newer "
                      "computer.")
    avx2 = probe.get("has_avx2") if isinstance(probe, dict) else None
    if avx2 is True:
        return "llama", ("This PC's CPU has AVX2, so it can run "
                         "llama.")
    if avx2 is False:
        return "gpt4all", ("This PC's CPU has no AVX2 (older "
                           "computers, like a ThinkPad T430, do not "
                           "have it), so it needs GPT4All.")
    return None, ("I could not tell whether this PC's CPU has "
                  "AVX2, so there is no recommendation — pick the "
                  "runner that fits your computer.")


def read_record(base=None):
    """The runner record, or None when there is none / it is
    unreadable / it names something that is not a runner.
    Never raises."""
    try:
        data = json.loads(_record_path(base).read_text(
            encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("runner") not in (None, "llama", "gpt4all"):
        return None
    return data


def write_record(base, runner, how=None, attempted=None, note=None):
    """Write the runner record, atomically. Returns (ok, error).

    ``runner`` is "llama", "gpt4all", or None (no runner —
    declined, or the install failed). ``how`` says how it got
    there in plain words; ``attempted`` names a runner that
    was tried and failed; ``note`` carries the plain message.
    Never raises."""
    if runner not in (None, "llama", "gpt4all"):
        return False, f"Not a runner: {runner!r}."
    # Keep the build fields from an earlier record (V32):
    # a new choice must not erase which binary, tag and
    # verification state were recorded for the install.
    record = {
        "runner": runner,
        "installed": how or "",
        "attempted": attempted,
        "note": note or "",
        "date": date.today().isoformat(),
    }
    try:
        old = read_record(base)
        if old:
            for key, value in old.items():
                if key.startswith("runner_"):
                    record[key] = value
    except Exception:
        pass
    try:
        from tools import safe_io
        safe_io.atomic_write_json(_record_path(base), record)
    except Exception as e:
        return False, ("Could not write the runner record (%s) — "
                       "the choice was not saved. Run the installer "
                       "again; if it keeps happening, check the disk "
                       "is not full and the folder is writable."
                       % e)
    return True, ""


def record_runner_build(base, path, version=None, tag=None,
                        verified=None, real_load=None, source=None,
                        size=None, mtime=None):
    """Record the installed runner binary's identity in
    self/runner.json (V32), alongside the choice record: which
    binary, its --version output, the release tag it came from,
    whether the download was hash-verified (True, False, or
    "winget"), and whether it passed a real load test. A later
    run reads this back instead of trusting "already there"
    blindly. ``size`` and ``mtime`` (V33) are the binary's size
    in bytes and last-changed time: the start-time re-check
    compares them against the file on disk, so a binary
    carried over from an older version is caught without
    running anything. Returns (ok, error). Never raises."""
    try:
        record = read_record(base) or {}
        record["runner_path"] = str(path)
        record["runner_version"] = version or ""
        record["runner_tag"] = tag or ""
        record["runner_verified"] = verified
        record["runner_real_load"] = real_load
        record["runner_source"] = source or ""
        # Size and time are only overwritten when given: an
        # installer re-recording the build without them must
        # not wipe the values a start-time re-check wrote.
        if size is not None:
            record["runner_size"] = size
        if mtime is not None:
            record["runner_mtime"] = mtime
        record["runner_checked"] = date.today().isoformat()
        from tools import safe_io
        safe_io.atomic_write_json(_record_path(base), record)
        return True, ""
    except Exception as e:
        return False, ("Could not write the runner record (%s) — "
                       "the build was not recorded. The runner "
                       "still works; run the installer again if it "
                       "is reported as unknown." % e)


def chosen_runner(base=None):
    """Which local runner to use: "llama", "gpt4all", or None.

    The record wins. With no record, what is actually
    installed decides: a llama-server binary found first,
    else an importable GPT4All package. None means no runner
    is installed at all. Never raises."""
    rec = read_record(base)
    if rec and rec.get("runner") in RUNNERS:
        return rec["runner"]
    try:
        from tools import runner as _runner
        if _runner.find_server():
            return "llama"
    except Exception:
        pass
    try:
        from tools import gpt4all_backend
        if gpt4all_backend.is_available():
            return "gpt4all"
    except Exception:
        pass
    return None


def runner_status(base=None):
    """Plain view of the runner choice, for `brain status`.

    {"runner", "source", "detail"} — source is "record" (the
    installer wrote it down), "legacy-llama" / "legacy-gpt4all"
    (no record; what is installed decided), or "none" (no
    runner at all). Never raises."""
    rec = read_record(base)
    chosen = chosen_runner(base)
    if rec and rec.get("runner") in RUNNERS:
        return {
            "runner": chosen,
            "source": "record",
            "detail": ("Runner: %s (picked at install%s)."
                       % (RUNNER_LABELS.get(chosen, chosen),
                          (" — " + rec.get("installed"))
                          if rec.get("installed") else "")),
        }
    if chosen == "llama":
        return {
            "runner": "llama",
            "source": "legacy-llama",
            "detail": ("Runner: llama (llama-server) — no record "
                       "yet, but a llama-server binary was found, "
                       "so that is what runs."),
        }
    if chosen == "gpt4all":
        return {
            "runner": "gpt4all",
            "source": "legacy-gpt4all",
            "detail": ("Runner: GPT4All — no record yet, but the "
                       "GPT4All package is installed, so that is "
                       "what runs."),
        }
    return {
        "runner": None,
        "source": "none",
        "detail": ("No brain runner is installed — Wren remembers "
                   "and does its rule jobs, but it cannot run a "
                   "brain until a runner is there. Run the "
                   "installer and pick one (llama for a newer "
                   "CPU, GPT4All for an older one without AVX2)."),
    }
