"""The Wren desktop GUI (tkinter, standard library only).

One window, one tab per area of the app:

- Chat — talk, with replies spoken aloud when Voice is on and
  a Listen button when Voice is on. Pictures Wren makes, and
  pictures and files the owner posts, live here too, inline
  in the chat log next to the words (V26 — there is no Images
  tab any more).
- Memory — search and browse forever memory, people, curiosities.
- Tools — one panel per capability (voice, system sound,
  schematics, needs, SDR/signals, network, research,
  multi-model, soak),
  each calling the same module the CLI calls.
- Switches — every switch with its plain-language explanation.
- Models — which models are on disk, which mode, RAM-honest.
- Projects — the project folders, with plain-file notes and a
  task list per project.

Rules the GUI follows, same as the CLI: graceful errors
everywhere (never a crash, plain words, never lose the owner's
words), offline-first, genderless language, no personal names
in code or labels. Long work (brain generation, file analysis)
runs in a background thread so the window never freezes; the
result is applied back on the main thread.
"""

import gc
import json
import logging
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod
from gui import donate as donate_mod
from gui import eye as eyemod
from gui import project_store as pstore
from gui import switches_info
from tools import brain
from tools import runner as runnermod
from tools import slots as slotsmod
from tools import venv_pip
from tools import curiosity
from tools import forever_memory as fm
from tools import input_queue as iqmod
from tools import vector_search as vs
from tools import reranker as rkmod
from tools import learn as learnmod
from tools import research as researchmod
from tools import needs as needsmod
from tools import network as netmod
from tools import schematics as schemmod
from tools import sdr as sdrmod
from tools import signals as sigmod
from tools import soak as soakmod
from tools import system_audio as sysaudio_mod
from tools import tasks as tasksmod
from tools import theme as thememod
from tools import steps_engine as stepsmod
from tools import permissions as permmod
from tools import safety_floor as safemod
from tools import tracker as trackermod
from tools import voice as voicemod
from tools import robot_hearing as rhmod
from tools import always_listening as almod
from tools import finance as financemod
from tools import desk as deskmod
from tools import calculator as calcmod
from tools import document_library as libmod
from tools import voice_notes as notesmod
from tools import watch_learn as watchmod
from tools import work_backup as backupmod
from tools import briefing as briefmod
from tools import diagnostics as diagmod
from tools import live_room as livemod
from tools.switches import eyes_free_active
from tools import reminder_tick as remindmod
from tools import think as thinkmod
from tools import thought_tray as traymod
from tools import two_model as twomod
from tools import model_picker as pickmod
from tools import vision as visionmod

# Chat-picture failures are logged here (V36, Nov 18): a
# picture that cannot be shown is never skipped silently —
# the failure is logged and one plain line goes in chat.
_log = logging.getLogger("wren.gui")

# Background workers started by App._run_in_thread, tracked so a
# caller can wait for them. A worker outliving the GUI that
# started it once crashed the test suite: the Models-tab refresh
# thread was still scanning models while a later test started a
# llama server — four -q aborts at the same stack (Stage 4 S0,
# Nov 12), while -v runs completed. The threads stay daemon, so
# they never block the app closing; the registry only lets a
# caller (a test teardown, a clean shutdown) wait for them.
_BG_THREADS = []
_BG_THREADS_LOCK = threading.Lock()


def wait_for_background_threads(timeout=15):
    """Join every tracked _run_in_thread worker still alive.
    Returns how many were still running when the wait started.
    Never raises; a worker stuck past the timeout is left alone
    instead of hanging the caller."""
    try:
        with _BG_THREADS_LOCK:
            live = [t for t in list(_BG_THREADS) if t.is_alive()]
        for t in live:
            t.join(timeout=timeout)
        return len(live)
    except Exception:
        return 0


# The cyclic garbage collector, held while a background worker
# runs. Tkinter objects must only be freed on the thread that
# created their interpreter (the main thread); a worker thread
# that triggers a cyclic collection can free a leftover widget
# or variable from a destroyed window — and Tcl aborts the
# process for it. That is what crashed the test suite four
# times (Stage 4 S0/S1, Nov 12): the Models-tab refresh worker
# collecting garbage while a later test started a llama server.
# Holding the collector while any _run_in_thread worker runs
# means no cyclic collection happens off the main thread, ever.
# Refcounting still frees ordinary garbage immediately, so the
# hold only delays cyclic garbage until the worker finishes;
# the counter makes nested/concurrent workers safe.
_GC_HOLD_LOCK = threading.Lock()
_GC_HOLD_COUNT = [0]


def _gc_hold():
    with _GC_HOLD_LOCK:
        if _GC_HOLD_COUNT[0] == 0:
            gc.disable()
        _GC_HOLD_COUNT[0] += 1


def _gc_release():
    with _GC_HOLD_LOCK:
        _GC_HOLD_COUNT[0] -= 1
        if _GC_HOLD_COUNT[0] <= 0:
            _GC_HOLD_COUNT[0] = 0
            gc.enable()


# The pieced avatar needs Pillow to MOVE. If it is not
# installed, the avatar still SHOWS — as a still image from
# gui/avatar/compat.py (pre-rendered resting frames, tkinter's
# built-in PhotoImage only) — and the chat does NOT go full
# screen for this reason. The compat loader (which imports
# only the standard library at its top, so it loads with no
# Pillow at all) picks the live panel when Pillow is present
# and the static panel when it is not. Pillow installs
# automatically at setup (install.py step 4b): from the bundled
# wheel when one matches the running Python, otherwise
# downloaded from PyPI on its own — no asking. A copy installed
# without it still degrades gracefully, as here, and says so
# plainly instead of silently leaving the avatar out.
# _AVATAR_AVAILABLE means some avatar panel can show (live or
# still); _AVATAR_LIVE means the moving one; _AVATAR_STATIC
# means the still fallback is showing.
def _load_avatar_compat():
    """Load gui/avatar/compat.py straight from its file, without
    going through the gui.avatar package. Needed exactly when
    Pillow is missing: the package's __init__ eagerly imports
    the PIL-bound renderer, so `from gui.avatar.compat import ...`
    fails with it — and the compat module is the one thing that
    must load with no Pillow at all. It imports only the standard
    library at its top, so a file-location load is safe."""
    import importlib.util
    path = BASE / "gui" / "avatar" / "compat.py"
    spec = importlib.util.spec_from_file_location(
        "wren_avatar_compat", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    try:
        from gui.avatar.compat import (
            avatar_panel_class, estimate_speak_ms_or_none,
            pillow_available, rest_frames_dir,
            static_avatar_panel_class)
    except Exception:
        # Pillow missing (or the package import failed for that
        # reason): load the stdlib-only compat module by path.
        _compat = _load_avatar_compat()
        avatar_panel_class = _compat.avatar_panel_class
        estimate_speak_ms_or_none = _compat.estimate_speak_ms_or_none
        pillow_available = _compat.pillow_available
        rest_frames_dir = _compat.rest_frames_dir
        static_avatar_panel_class = _compat.static_avatar_panel_class
    AvatarPanel = avatar_panel_class()
    estimate_speak_ms = estimate_speak_ms_or_none()
    _AVATAR_LIVE = pillow_available()
    _AVATAR_AVAILABLE = AvatarPanel is not None
    _AVATAR_STATIC = _AVATAR_AVAILABLE and not _AVATAR_LIVE
    _StaticAvatarPanel = static_avatar_panel_class()
except Exception:
    AvatarPanel = None
    _StaticAvatarPanel = None
    estimate_speak_ms = None
    rest_frames_dir = None
    _AVATAR_LIVE = False
    _AVATAR_AVAILABLE = False
    _AVATAR_STATIC = False

# The one plain-words line for a missing Pillow, used everywhere
# the avatar shows as a still image for that reason — so the
# install-time wording and the runtime wording can never drift
# apart again. V36, Nov 18: the remedy is the venv command, never
# bare "pip install Pillow" — a bare pip install lands in the
# system Python and Wren still cannot see it.
_AVATAR_NEEDS_PILLOW = (
    "The avatar is showing as a still image because Pillow, "
    "an image library, is not installed here — it cannot move "
    "or do expressions without Pillow. Run the installer "
    "again — it installs Pillow on its own now — or install "
    "Pillow with: %s." % venv_pip.venv_pip_command("Pillow"))

PROJECTS_DIR = BASE / "projects"


def open_external(path):
    """Open a file in the system's own viewer. Returns
    (ok, message)."""
    try:
        if os.name == "nt":
            os.startfile(str(path))  # noqa: S606 — owner-chosen file
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True, "Opened in the system viewer."
    except Exception as e:
        return False, ("I could not open that in the system viewer "
                       "(%s)." % e.__class__.__name__)


def slots_tree_values(row):
    """One slots-tree row as (slot, model, status, RAM) strings —
    pure, headless-testable. The slot column carries the number
    and the label; RAM is the estimated resident cost, or a dash
    when the slot holds nothing resident."""
    ram = row.get("estimated_ram_gb") or 0.0
    return (f"{row['number']}. {row['label']}",
            row.get("model") or "(no model)",
            row.get("status", "waiting"),
            f"{ram:.2f} GB est." if ram else "—")


def format_slots_ram_line(summary):
    """The RAM-honest line under the slots tree: estimated resident
    total vs measured RAM, and what is loaded vs waiting."""
    ram = summary.get("system_ram_gb")
    ram_text = (f"{ram:.1f} GB" if ram else "could not be measured")
    loaded = ", ".join(summary.get("loaded") or []) or "nothing"
    waiting = ", ".join(summary.get("waiting") or []) or "nothing"
    return (
        f"Loaded now ({summary.get('loaded_count', 0)}): {loaded} — "
        f"estimated resident RAM "
        f"{summary.get('estimated_loaded_gb', 0.0):.2f} GB. "
        f"Waiting ({summary.get('waiting_count', 0)}): {waiting}. "
        f"All slots loaded at once would be about "
        f"{summary.get('estimated_all_gb', 0.0):.2f} GB estimated, "
        f"against {ram_text} measured RAM. On a weak machine slots "
        f"swap in and out instead of all sitting loaded.")


_KIND_NEEDS = {
    "gguf": "Needs a GGUF model file in models/.",
    "gen": "Needs its generation model file.",
    "tool": "Needs no model file — runs on demand.",
}


def format_slots_legend(summary):
    """One plain line per slot: what it does and what kind of
    model it needs. The tree shows label + model + status + RAM;
    this is the note that says what each slot is for. Pure,
    headless-testable."""
    lines = []
    for row in summary.get("slots") or []:
        need = _KIND_NEEDS.get(row.get("kind"), "")
        lines.append("%d. %s — %s %s" % (
            row["number"], row["label"],
            (row.get("purpose") or "").strip(), need))
    return "\n".join(lines)


def format_brain_status(st):
    """Plain-text rendering of brain.status()."""
    lines = ["Wren — model status"]
    ram = st.get("system_ram_gb")
    if ram:
        lines.append("Hardware tier (from measured RAM): %s (RAM %.1f GB)"
                     % (st.get("hardware_tier"), ram))
    else:
        lines.append("Hardware tier: %s (RAM could not be measured)"
                     % st.get("hardware_tier"))
    for slot, r in (st.get("slots") or {}).items():
        if r.get("model"):
            lines.append("  %s: %s (%s), tier %s, context %s, "
                         "output reserve %s, prompt budget %s"
                         % (slot, r["model"], r["file"], r["tier"],
                            r["context"], r["output_reserve"],
                            r["prompt_budget"]))
        else:
            lines.append("  %s: NO BRAIN LOADED — rule tools only" % slot)
    ol = st.get("ollama") or {}
    if ol.get("running"):
        lines.append("  Ollama: running at %s (version %s), models: %s"
                     % (ol.get("url"), ol.get("version") or "unknown",
                        ", ".join(ol.get("models") or [])
                        or "(none installed)"))
    else:
        lines.append("  Ollama: not running (%s)"
                     % (ol.get("error") or "no Ollama here"))
    return "\n".join(lines)


def format_multimodel_status(st):
    """Plain-text rendering of brain.multimodel_status()."""
    lines = ["Multi-model: %s" % ("ON" if st.get("enabled") else "OFF"),
             "Heavy tasks (more than one model — primary answers, "
             "a second model critiques, the reply merges the "
             "critique): " + ", ".join(st.get("heavy_tasks") or []),
             "Everything else: single-model, fast path."]
    if st.get("system_ram_gb"):
        lines.append("This machine: %.1f GB RAM, tier %s"
                     % (st["system_ram_gb"], st.get("hardware_tier")))
    rep = st.get("representative_pair") or {}
    if rep.get("primary_model"):
        lines.append("Representative heavy task (design): primary %s, "
                     "critic %s%s"
                     % (rep["primary_model"], rep["critic_model"],
                        " — weak check: the same model re-reads its "
                        "own answer, because no second model file is "
                        "on disk." if rep.get("weak_check") else ""))
        lines.append("  mode on this machine: %s — %s"
                     % (rep.get("mode"), rep.get("reason", "")))
        if rep.get("primary_gb_estimated") is not None:
            lines.append("  estimated resident RAM: primary %s GB, "
                         "critic %s GB, total with headroom %s GB"
                         % (rep["primary_gb_estimated"],
                            rep["critic_gb_estimated"],
                            rep["total_gb_estimated"]))
    elif rep.get("note"):
        lines.append("  %s" % rep["note"])
    elif rep.get("error"):
        lines.append("  %s" % rep["error"])
    loaded = st.get("loaded_now") or []
    if loaded:
        lines.append("Loaded right now: "
                     + ", ".join("%s (port %s)" % (s["model"], s["port"])
                                 for s in loaded))
    else:
        lines.append("Loaded right now: nothing — no server is running.")
    last = st.get("last_run") or {}
    if last:
        lines.append("Last multi-model run: %s — %s, primary %s, "
                     "critic %s%s"
                     % (last.get("task"), last.get("mode"),
                        last.get("primary_model"),
                        last.get("critic_model"),
                        " — the critic found issues."
                        if last.get("critique_found_issues")
                        else " — the critic found nothing to correct."))
    return "\n".join(lines)


def avatar_layout(size, avatar_on):
    """Pure layout rule for the Chat tab, headless-testable.

    Returns (effective_size, chat_weight, avatar_weight).
    Switch OFF always wins -> ("off", 1, 0). "big" -> ("big", 1, 3).
    Anything else (incl. a stale "off" size with the switch ON, or
    an unknown size) -> ("half", 1, 1). Plain weights, no uniform
    group: with a zero-weight column a uniform group would hand
    the empty column a chunk of the chat's width."""
    if not avatar_on:
        return ("off", 1, 0)
    if size == "big":
        return ("big", 1, 3)
    return ("half", 1, 1)


def format_voice_status(st):
    """Plain-text rendering of voice.voice_status(). The Voice
    line shows the EFFECTIVE state (Stage 2 S0): ON when the
    Voice switch is on, or when Eyes-free mode is effective —
    with "(eyes-free)" when eyes-free is the leg doing it."""
    effective = bool(st["voice"]) or bool(st.get("eyes_free_active"))
    suffix = (" (eyes-free)" if (st.get("eyes_free_active")
                                 and not st["voice"]) else "")
    lines = ["Voice: %s%s; duplex listening: %s"
             % ("ON" if effective else "OFF", suffix,
                "ON" if st["duplex_listening"] else "OFF")]
    if st.get("blocked_reason"):
        lines.append("  %s" % st["blocked_reason"])
    if st.get("duplex_blocked_reason"):
        lines.append("  duplex: %s" % st["duplex_blocked_reason"])
    lines.append("  speech engine: %s%s"
                 % (st["tts_engine"],
                    (" — %s" % st["tts_reason"]) if st["tts_reason"] else ""))
    lines.append("  listening: %s"
                 % (st["stt_reason"]
                    or "Vosk + microphone library ready"))
    lines.append("  hands-free mode: %s"
                 % st.get("handsfree_mode", "5s"))
    lines.append("  Vosk model folder: %s" % st["vosk_model"])
    if st.get("piper_voice"):
        lines.append("  Piper voice model: %s" % st["piper_voice"])
    lines.append("  Headphones recommended for duplex listening — "
                 "through speakers the reply may feed back into "
                 "the microphone (echo).")
    return "\n".join(lines)


def format_scope_line(scope):
    """One plain line for one standing permission scope,
    headless-testable. A scope that is granted but not ready
    (the Discord scope before its channel is named) says so."""
    state = "ON" if scope.get("granted") else "OFF (revoked)"
    ready = "" if scope.get("ready") else " — not ready yet"
    channel = scope.get("channel")
    if channel:
        ready += " (channel: %s)" % channel
    return "%s — %s%s\n  %s" % (scope.get("id") or "?",
                                 state, ready,
                                 scope.get("description") or "")


def format_review_tab_text(summary, self_changes=None):
    """The Review & Permissions tab's text from a permissions
    status summary, headless-testable. The gate itself has no
    switch — this text says so, plainly, at the top. The
    unattended switch is separate from the gate (it turns off
    the asking, never the gate) and its state is shown here
    too, with the job types that have earned it. (Nov 24: the
    deny-always wall is gone by owner order — the "Never
    allowed" section it used to fill is gone with it.)"""
    lines = [
        "Permissions — the gate. There is no switch for this: "
        "a gate that can be switched off is not a gate. "
        "The gate asks first, then allows. "
        "The Master switch stops all of it.",
        "",
    ]
    if summary.get("unattended"):
        graduated = summary.get("graduated_job_types") or []
        if graduated:
            lines.append(
                "Unattended access: ON — jobs run without "
                "asking, earned or not. Job types that have "
                "earned trust (10 clean runs): %s"
                % ", ".join(graduated))
        else:
            lines.append(
                "Unattended access: ON — jobs run without "
                "asking, earned or not.")
    else:
        lines.append(
            "Unattended access: OFF — every job asks. Turn it on "
            "and jobs run on their own, earned or not.")
    lines.append("")
    lines.append(
        "Standing permissions (%d):" % len(summary.get("scopes") or []),
    )
    for scope in summary.get("scopes") or []:
        lines.append(format_scope_line(scope))
    lines.append("")
    lines.append("Refused and recorded: %d"
                 % (summary.get("refusals") or 0))
    lines.append("")
    lines.append(summary.get("review_text")
                 or "Nothing waiting for you.")
    # Self-access (V27): what Wren changed about itself — the
    # same short list the brain answers with in chat. Done,
    # proposed, refused, and undone are all shown, newest
    # first, so the owner can see every self-change and undo
    # one from chat ("undo that" / "don't do that again").
    lines.append("")
    lines.append("What I changed about myself (%d):"
                 % len(self_changes or []))
    if not self_changes:
        lines.append("(nothing yet — ask \"what did you change "
                     "about yourself\" and I will tell you.)")
    for change in reversed(self_changes or []):
        lines.append("- %s: %s (%s)"
                     % (change.get("day") or "?",
                        change.get("announcement") or
                        change.get("detail") or "?",
                        change.get("status") or "?"))
    return "\n".join(lines)


def format_allowlist_section(entries, refusals=None):
    """The app allowlist as shown on the Review tab, headless-
    testable: every allowed app, and how many refusals have
    been recorded. An empty list says so plainly — an empty
    allowlist refuses every app, so the owner must see it."""
    entries = entries or []
    lines = ["App allowlist (%d app(s) — anything not on it is "
             "refused, and the refusal is recorded):"
             % len(entries)]
    if not entries:
        lines.append("(none — every app is refused until one is "
                     "added.)")
    for entry in entries:
        lines.append("- %s (%s)%s"
                     % (entry.get("name") or entry.get("id") or "?",
                        entry.get("kind") or "app",
                        (": %s" % entry.get("note"))
                        if entry.get("note") else ""))
    lines.append("Refused and recorded: %d"
                 % len(refusals or []))
    return "\n".join(lines)


def format_trusted_section(names=None, pending=None, declined=None):
    """The trusted-people list as shown on the Review tab,
    headless-testable (Nov 15, trust model): who the owner
    trusts, who Wren is still waiting on an answer for, and
    who the owner said no to. An empty list says so plainly
    — with no one trusted, only the owner is fully trusted."""
    names = names or []
    pending = pending or []
    declined = declined or []
    lines = ["People I trust (the owner chose them — Wren asks "
             "before trusting anyone new):"]
    if not names:
        lines.append("(no one yet — just the owner, who is fully "
                     "trusted always.)")
    for name in names:
        lines.append("- %s" % name)
    if pending:
        lines.append("Still waiting on an answer for: %s."
                     % ", ".join(pending))
    if declined:
        lines.append("Said no to: %s." % ", ".join(declined))
    return "\n".join(lines)


class WrenGui:
    """The whole window. Built in __init__; run() starts the
    main loop. Every long job goes through _run_in_thread so the
    window stays responsive, and every button handler is guarded
    so a failure shows as plain text, never a crash."""

    def __init__(self, root):
        self.root = root
        root.title("Wren")
        root.geometry("980x720")
        # Minimum chat width 300 px: the avatar panel is height-bound
        # and the window must never squeeze the chat below this.
        root.minsize(900, 620)
        self._photo = None          # kept alive: raster image on show
        self._last_svg = None       # last generated drawing, if any
        self._current_project = None
        self._tasks_stop_event = None
        self._tasks_running = False
        # Startup runner warning (V40.1, Nov 24, 2026): the
        # dependency check can name the wrong runner while the
        # brain still loads on the real one. _brain_server_live
        # is set when a startup load reports a server running
        # on a port; _runner_warning_posted remembers that a
        # runner warning was already shown, so the load report
        # can correct it. Session-only.
        self._brain_server_live = False
        self._runner_warning_posted = False
        # Steps engine (Stage 1): the plan awaiting approval, a
        # running steps job, and its stop event. A stop finishes
        # the step in progress, saves state, and stops.
        self._steps_job = None
        self._steps_running = False
        self._steps_stop_event = None
        # Background-jobs loop (Stage 2 S1): the poll loop's stop
        # event and running flag. A stop finishes the job in
        # progress, files its report, and stops.
        self._bgjobs_running = False
        self._bgjobs_stop_event = None
        # Watch & learn (V6): the live recording session and its
        # pynput listeners, if any. None when not watching.
        self._watch_session = None
        self._watch_mouse = None
        self._watch_keys = None
        # One shared Speaker for the life of the window: the lips
        # sync reads its .speaking flag, which a new Speaker per
        # reply could never provide.
        self._speaker = voicemod.Speaker()
        # The waiting line (Nov 22, Bunny's queue): messages typed
        # or spoken while Wren is busy wait here, in order, until
        # the brain is free. One line for the whole window — typed
        # and heard messages feed the same queue.
        self._input_queue = iqmod.InputQueue()
        # Avatar state. The avatar is OFF by default (fresh install
        # is full-screen chat until the owner turns it on).
        self._avatar_panel = None
        self._avatar_available = _AVATAR_AVAILABLE
        self._avatar_static = _AVATAR_STATIC
        self._avatar_missing_announced = False
        self._avatar_last_speaking = False
        self._avatar_last_listening = False
        self._handsfree_on = False
        self._handsfree_loop = None
        # Always-listening voice mode (V21): button-controlled,
        # no switch. None when off.
        self._always_listening_on = False
        self._always_listening_loop = None
        self._always_listening_capture = None
        self._always_listening_session = None
        # Voice separation session (ported from Neuro Sentin PC
        # 2026-11-09): the separator + embed fn live here while a
        # session runs, RAM only, forgotten when it ends. Started
        # lazily on the first Listen press while the switch is on.
        self._voice_sep = None
        self._voice_embed_fn = None
        # Owner recognition (Stage 5 S7): one coordinator for
        # the whole App, so a pending "which face are you?"
        # survives across turns. Its separator and room refs
        # are refreshed on every use (both come and go); the
        # talker is loaded fresh by the coordinator itself.
        self._owner_rec = None
        # Voice letters offer (Nov 13): the spoken offer for
        # Wren's Open Questions, and the walkthrough it starts.
        # _letters_offer_pending is the one-turn answer window
        # after the offer is spoken; _letters_walkthrough is
        # None, or {"letters": [...], "index": int} while she
        # talks through the waiting letters one by one.
        # _letters_question_pending is set when a question
        # asked mid-walkthrough falls through to the brain:
        # after that answer finishes speaking, Wren says once,
        # briefly, that she is still on the same letter. Both
        # are session-only — the offered record itself lives in
        # self/letters_voice.json (tools/letters_voice.py).
        self._letters_offer_pending = False
        self._letters_walkthrough = None
        self._letters_question_pending = False
        # Video render progress (Nov 13): the render now runs
        # in the background, so the GUI watches it — _video_watch
        # is None, or {"job_dir", "last_stage"} while a render
        # runs; _video_last_poll throttles the watch to once a
        # second. The finished row lands in chat from the watch,
        # not from the turn that started the render, so it
        # arrives whatever tab is showing.
        self._video_watch = None
        self._video_last_poll = 0.0
        self._handsfree_last_partial = ""
        self._handsfree_committed = ""
        self._avatar_fit_after_id = None
        self._speak_until_ms = None
        self._chat_wrap_last = 0
        # Eyes-free voice navigation (Stage 3 S3-8): the chat
        # history as data, so "read that again" / "next" /
        # "previous" can walk it by voice alone. _append_chat
        # records every line here; _voice_nav_index is the
        # message last spoken (-1 = none yet).
        self._chat_history = []
        self._voice_nav_index = -1
        self._status_var = tk.StringVar(value="Ready.")
        # The waiting line's count, shown under the entry box
        # ("2 messages waiting") — empty when nothing waits.
        self._queue_label_var = tk.StringVar(value="")
        # Window colour (Theme): loaded before the window is
        # built, so the first paint is already the saved colour
        # — never the stock grey first and the chosen colour
        # after. An invalid or missing saved colour falls back
        # to the default plainly (tools/theme.py never raises).
        self._theme_color, _theme_note = thememod.load_theme()
        # Text colour: the saved pick, or None (the text
        # follows the window — black on light, white on dark).
        # Loaded before the window shows, like the window
        # colour.
        self._text_color_pick, _text_note = (
            thememod.load_text_color())
        self._apply_theme(self._theme_color)
        self._build()
        self._apply_text_color()
        self._refresh_switches()

        # Daily backup check (V6): same rule as the CLI — when a
        # day has passed since the last backup, back up now, in a
        # worker thread so launch never waits on it. A failure is
        # one status line, never a crash, never a popup. The
        # thread never touches Tk itself: it puts its result in a
        # queue and the main thread picks it up with after(),
        # because root.after() from a worker thread can raise
        # "main thread is not in main loop" before mainloop starts.
        _launch_q = queue.Queue()

        def _launch_backup():
            try:
                result = backupmod.daily_check()
            except Exception as e:
                _launch_q.put(("error", e.__class__.__name__))
                return
            _launch_q.put(("done", result))

        threading.Thread(target=_launch_backup, daemon=True).start()

        def _poll_launch_backup():
            try:
                kind, value = _launch_q.get_nowait()
            except queue.Empty:
                self.root.after(200, _poll_launch_backup)
                return
            if kind == "error":
                self._set_status(
                    "I could not check whether a backup was due (%s) — "
                    "carrying on." % value)
            else:
                self._refresh_backup_status()
                if value.get("ran"):
                    # Companion-initiated: the backup ran on its
                    # own at launch, so the message goes in the
                    # chat history first, then on screen.
                    self._notify_chat(
                        "Wren", value.get("message") or "Backed up.")
                    self._set_status(
                        value.get("message") or "Backed up.")

        self.root.after(200, _poll_launch_backup)
        # Reminders at launch (V6): one quiet line in the chat log,
        # only when something is actually due. reminder_lines()
        # already returns [] when blocked, so nothing is ever
        # surfaced with master off.
        try:
            _lines = trackermod.reminder_lines()
        except Exception:
            _lines = []
        if _lines:
            # Companion-initiated (due at launch, unasked): the
            # chat row is stored first, then shown on screen.
            self._notify_chat("Wren", "Reminders:\n" + "\n".join(_lines))

        # A stored hands-free ON never auto-starts listening: a
        # fresh launch always starts hands-free OFF (listening
        # needs a live session + an explicit start).
        if switches_info.read_switches().get("handsfree"):
            switches_info.set_switch("handsfree", False, bundle=False)
        # 200 ms sync tick: pushes the real TTS / listening state
        # into the avatar panel, change-gated so a steady state
        # recomposes nothing.
        self.root.after(200, self._avatar_sync_tick)
        self.root.after(60000, self._v15_tick)
        # Heartbeat launch catch-up (Bunny, Nov 22): findings
        # parked unseen while the window was closed surface as
        # chat lines on next launch, oldest first. It only
        # delivers what was already found — it never runs the
        # check at launch.
        self.root.after(5000, self._heartbeat_catch_up)
        # Look-and-talk + watch-you-play drivers (audit gaps
        # W3/W6): the Looker and GameWatcher live here and are
        # driven from the 60-second V15 tick. None until their
        # switch turns on; _looker_failed remembers a session
        # that could not start (no camera) so the tick does not
        # retry it every minute until the switch cycles off.
        self._looker = None
        self._looker_failed = False
        self._watcher = None
        # Real-time vision (Nov 28, V40.2): the screen-watch
        # session the GUI never had a driver for (audit gap —
        # nothing ever called attach_screen), the interval it
        # runs at, and the held vision-model server for the
        # real-time mode. None until their mode turns on; the
        # screen session is re-created when its interval
        # changes, so the two modes never share a stale one.
        self._screen_session = None
        self._screen_interval = None
        self._screen_failed = False
        self._latest_look_vlm = None
        self._vision_server = None
        self._vision_status_shown = ""
        # Stage 3 S3-7 — the live room tick: one decider tick
        # every 5 seconds while the room is live, so the
        # decider's picks actually happen in a room rather
        # than on demand. Self-rescheduling, guarded
        # throughout — a failed tick is quiet, never a crash,
        # and the tick always re-arms.
        self._room_eye = "looking"
        self._room_live = False
        self._room_answering = False
        # The seeing loop (Stage 4 S4): one loop for the app,
        # holding vision observations until the thinker or the
        # decider judges them. Created lazily — nothing sees
        # until a looker or screen session feeds it.
        self._seeing_loop = None
        # The daemon (Stage 4 S8): starts with the program
        # when the switches allow it. Both gates default OFF,
        # so this refuses quietly in the default state —
        # nothing runs until she turns them on.
        self._daemon = None
        self._maybe_start_daemon()
        # The remote endpoint (Stage 5 S5): starts with the
        # program when the switches allow it, like the daemon.
        # A hand-stop (remote stop, or the phone's Stop
        # control) stays stopped until the program restarts
        # or remote start runs — the tick enforces the kill,
        # never re-opens the door.
        self._remote_endpoint = None
        self._remote_hand_stopped = False
        self._remote_session_shown = False
        self._maybe_start_remote()
        self.root.after(self._room_tick_ms(), self._room_tick)
        # Steps engine (Stage 1): a half-finished job found on
        # reopen is paused, never running — Wren asks whether
        # to carry on, in its own words (V40.7: the brain
        # phrases the ask from the job's facts, never a fixed
        # template), and waits for the Carry on button on the
        # Projects tab. Never a popup, never auto-resumed.
        try:
            _unfinished = stepsmod.find_unfinished_jobs()
        except Exception:
            _unfinished = []
        if _unfinished:
            _job = _unfinished[0]
            try:
                self._announce_resume(_job)
            except Exception:
                pass
        try:
            self._refresh_steps_resume()
        except Exception:
            pass
        # Startup model load (V19): the stored model picks load
        # back automatically, so the owner never re-picks or
        # re-loads after a restart. Scheduled with after() (not
        # run now) so launch never waits on a model load, and
        # so a GUI built in a test — where mainloop never runs —
        # never starts a real server. The load itself runs in a
        # worker thread; the result lands in chat + the status
        # line from the main thread. A missing pick is a plain
        # note, never a crash, never a block on starting.
        self.root.after(1000, self._startup_load_models)
        # Startup dependency check (V32): what Wren needs to
        # run, checked once at startup, in a worker thread —
        # the small memory models are auto-downloaded when
        # missing, everything else is reported plainly. Quiet
        # when all is well; a note in chat + the status line
        # when something required is missing. Scheduled with
        # after() (not run now) so launch never waits on it.
        self.root.after(2000, self._startup_dependency_check)

    # -- small helpers ------------------------------------------------

    def _set_status(self, text):
        self._status_var.set(text)

    def _run_in_thread(self, label, fn, done):
        """Run fn() off the main thread; call done(ok, value) back
        on the main thread. fn's exceptions arrive as ok=False.
        The worker is named and tracked in _BG_THREADS so a test
        teardown (or a clean shutdown) can wait for it — a worker
        outliving its GUI once crashed the suite (Stage 4 S0).
        The cyclic collector is held while the worker runs (see
        _gc_hold): a worker thread must never trigger a cyclic
        collection, because it can free a Tkinter object from a
        destroyed window and Tcl aborts the process for it."""
        self._set_status(label + " …")
        q = queue.Queue()

        def _work():
            _gc_hold()
            try:
                try:
                    q.put((True, fn()))
                except Exception as e:  # never let a thread die silently
                    q.put((False, e))
            finally:
                _gc_release()
                with _BG_THREADS_LOCK:
                    try:
                        _BG_THREADS.remove(threading.current_thread())
                    except ValueError:
                        pass

        thread = threading.Thread(target=_work, daemon=True,
                                  name="wren-bg")
        with _BG_THREADS_LOCK:
            _BG_THREADS.append(thread)
        thread.start()

        def _poll():
            try:
                ok, value = q.get_nowait()
            except queue.Empty:
                self.root.after(100, _poll)
                return
            if ok:
                self._set_status("Ready.")
            else:
                self._set_status("Something went wrong: %s" % value)
            done(ok, value)

        self.root.after(100, _poll)

    def _show_text(self, widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _owner_label(self):
        """The label for the owner's turns in the chat box (V36,
        Nov 18): once Wren knows the owner's name, the label is
        the NAME ("Bunny:") instead of "Owner:" — until it knows
        the name it stays "Owner:", and if the name is forgotten
        it falls back to "Owner:". The name comes from the same
        people-memory the brain already uses (fm.owner_name),
        never hard-coded, never guessed. Never raises."""
        try:
            name = fm.owner_name(fm.load_people(), fm.load_memories())
            return name or "Owner"
        except Exception:
            return "Owner"

    def _append_chat(self, who, text):
        if who == "Owner":
            who = self._owner_label()
        self.chat_log.configure(state="normal")
        self.chat_log.insert("end", "%s: %s\n\n" % (who, text))
        self.chat_log.see("end")
        self.chat_log.configure(state="disabled")
        # Eyes-free (Stage 3 S3-8): the same line, as data, so
        # voice navigation can walk the chat without reading
        # the screen. A failed append still records the line —
        # the history is the navigation, not the widget.
        try:
            self._chat_history.append({"who": who, "text": text})
        except Exception:
            pass

    def _note_picture_not_shown(self, why, path):
        """Log a chat-picture failure AND say so in chat, in
        plain words (V36, Nov 18) — a picture that cannot be
        shown is never skipped silently. The words are already
        out; the owner still needs to know the picture did not
        appear, and why. Never raises."""
        try:
            _log.warning("chat picture not shown (%s): %s", why, path)
        except Exception:
            pass
        try:
            self._append_chat(
                "Wren",
                "I couldn't show that picture — %s: %s" % (why, path))
        except Exception:
            pass

    def _append_chat_image(self, path):
        """Show a picture in the chat log beside the words
        (V26 self-expression). The picture is embedded in the
        chat Text widget itself — it never touches the avatar
        panel, its background, or the theme, so the V24
        avatar-colour guard cannot regress through here: no
        recolour runs, no panel is touched. A picture that
        cannot be shown is NEVER skipped silently (V36, Nov
        18 — a tester only ever saw the save path, because
        the reply parser missed his spaced folder and this
        failed quietly): the failure is logged and one plain
        line goes in chat saying what went wrong. Returns
        True when the picture is on screen. Never raises."""
        try:
            if not path:
                _log.warning("chat picture: no path given")
                return False
            if not Path(path).is_file():
                self._note_picture_not_shown(
                    "the file isn't there", path)
                return False
            from PIL import Image, ImageTk
            img = Image.open(path)
            img.thumbnail((360, 360))
            photo = ImageTk.PhotoImage(img)
            if not hasattr(self, "_chat_images"):
                self._chat_images = []
            self._chat_images.append(photo)
            # This picture is the one in chat now (for "describe
            # this picture" and "open this picture").
            try:
                from tools import chat_attach as _attachmod
                _attachmod.note_picture(path)
            except Exception:
                pass
            self.chat_log.configure(state="normal")
            self.chat_log.image_create("end", image=photo)
            self.chat_log.insert("end", "\n")
            self.chat_log.see("end")
            self.chat_log.configure(state="disabled")
            try:
                self._chat_history.append(
                    {"who": "Wren",
                     "text": "[Picture: %s — an impression of "
                             "the thought above]"
                             % Path(path).name})
            except Exception:
                pass
            return True
        except Exception as exc:
            _log.warning("chat picture: could not show %s: %s",
                         path, exc)
            try:
                self.chat_log.configure(state="disabled")
            except Exception:
                pass
            self._note_picture_not_shown(
                "the file wouldn't open", path)
            return False

    def _save_reply_picture(self, path):
        """\"Save this picture\" (V36): the picture in chat,
        copied to a folder the person picks. The picker
        chooses where it goes; the plain name is the default.
        The chat says plainly where it was saved (or why it
        could not be). Never raises; returns True when the
        picture is saved."""
        try:
            from tools import chat_attach as _attachmod
            if not path or not Path(path).is_file():
                self._append_chat(
                    "Wren",
                    "I couldn't save that picture — the file "
                    "isn't there: %s" % path)
                return False
            dest = filedialog.asksaveasfilename(
                defaultextension=Path(path).suffix or ".png",
                filetypes=[("Pictures",
                            "*.png *.jpg *.jpeg *.gif *.bmp *.webp"),
                           ("All files", "*.*")],
                initialfile=Path(path).name,
                title="Save this picture")
            if not dest:
                return False
            _ok, _msg = _attachmod.save_picture(
                path, dest_path=dest)
            self._append_chat("Wren", _msg)
            return _ok
        except Exception:
            return False

    def _maybe_show_reply_picture(self, reply):
        """A reply naming a saved picture file ("Picture saved
        to ...png", the picture door's own wording), a picture
        to show ("Picture shown: <path>", the show-picture
        door), a picture to save ("Save this picture: <path>",
        V36 — the person picks where it goes), or a file to
        open ("Open in viewer: <path>", the open-picture door)
        shows that picture in chat beside the words, saves it,
        or opens it in the system viewer.
        The reply text is the source of truth. A path may
        hold spaces — a Wren folder like "Wren v35
        Linux__mac__pc" does — so the "Picture saved to"
        match runs to the picture extension, not to the first
        space (V36, Nov 18: \\S+ never matched a spaced path,
        so the picture never showed), and a trailing full
        stop from the sentence ("...png.") is stripped from
        every marker before the file is looked up. Never
        raises."""
        try:
            import re as _re

            def _clean(p):
                return (p or "").strip().strip("\"'").rstrip(
                    ".").strip()

            m = _re.search(
                r"Picture saved to (.+?\.(?:png|jpg|jpeg|gif|bmp|webp))"
                r"(?:[\.\"',\)\s]|$)", reply or "", _re.IGNORECASE)
            if m:
                return self._append_chat_image(_clean(m.group(1)))
            m = _re.search(r"Picture shown: (.+?)(?:\n|$)",
                           reply or "", _re.IGNORECASE)
            if m:
                return self._append_chat_image(_clean(m.group(1)))
            m = _re.search(r"Save this picture: (.+?)(?:\n|$)",
                           reply or "", _re.IGNORECASE)
            if m:
                return self._save_reply_picture(_clean(m.group(1)))
            m = _re.search(r"Open in viewer: (.+?)(?:\n|$)",
                           reply or "", _re.IGNORECASE)
            if m:
                _ok, _msg = open_external(_clean(m.group(1)))
                if not _ok:
                    self._set_status(_msg)
                return _ok
            return False
        except Exception:
            return False

    def _attach_file_dialog(self):
        """Pick a file to post to chat (V26). Never raises."""
        try:
            path = filedialog.askopenfilename(
                title="Post a picture or a file to chat",
                filetypes=[("Pictures", "*.png *.jpg *.jpeg *.gif "
                            "*.bmp *.webp"),
                           ("Documents", "*.txt *.md *.csv *.pdf "
                            "*.docx *.xlsx *.pptx *.html *.epub"),
                           ("All files", "*.*")])
        except Exception:
            return
        if path:
            self._attach_file(path)

    def _attach_file(self, path):
        """Post one picture or file to chat (V26): the owner
        line, the picture inline when there is one, and
        Wren's read/describe reply — or, when the owner typed
        a question with it, a brain turn with the file as
        context. A failed read never breaks the turn: the
        plain refusal is the reply, and chat carries on.
        Never raises."""
        try:
            if not path:
                return
            from tools import chat_attach as attachmod
            question = (self.chat_entry.get() or "").strip()
            if question:
                self.chat_entry.delete(0, "end")
            record = attachmod.handle_attachment(path, question)
            what = ("picture" if record.get("kind") == "image"
                    else "file")
            self._notify_chat("Owner", "[Attached %s: %s]"
                              % (what, record.get("name")))
            if record.get("display_path"):
                self._append_chat_image(record["display_path"])
            if question and record.get("kind") == "document" \
                    and record.get("text"):
                self._ask_about_attachment(question, [record])
                return
            if question and record.get("kind") == "image":
                try:
                    sw = switches_info.read_switches()
                    vision_on = bool(sw.get("vision_vlm"))
                except Exception:
                    vision_on = False
                if vision_on and record.get("description"):
                    self._ask_about_attachment(question, [record])
                    return
                # The vision model is off (or gave nothing):
                # the refusal is the reply, no brain turn about
                # a picture Wren cannot see.
                self._notify_chat("Wren", record.get("reply")
                                  or "I could not look at that "
                                  "picture.")
                return
            self._notify_chat("Wren", record.get("reply")
                              or "I could not take that file.")
        except Exception:
            try:
                self._notify_chat(
                    "Wren", "I could not take that file — chat "
                    "carries on, nothing was lost.")
            except Exception:
                pass

    def _ask_about_attachment(self, question, records):
        """A brain turn about an attached file: the file's
        contents ride in the prompt (see gui/chat.py
        chat_turn, attachments=), so the reply answers about
        it. Runs off the main thread, like a sent message.
        Never raises."""
        try:
            def _work():
                return chatmod.chat_turn(
                    question, attachments=records)

            def _done(ok, value):
                try:
                    self._send_btn.configure(
                        text="Send", command=self._send_chat)
                except Exception:
                    pass
                if not ok:
                    # Plain human wording (V40.7): no error
                    # code, no raw error text.
                    self._notify_chat(
                        "Wren", "I could not answer that — "
                        "your words are already saved, nothing "
                        "was lost.")
                    return
                result = value or {}
                # No fixed fallback string (V40.7): when the
                # brain has no reply, chat_turn already asked
                # the brain once for a fallback in its own
                # words — an empty reply here means silence,
                # and silence is shown as nothing.
                reply = (result.get("reply") or "").strip()
                if reply:
                    self._append_chat("Wren", reply)
                    try:
                        self._maybe_show_reply_picture(reply)
                    except Exception:
                        pass
                if self._avatar_panel is not None:
                    self._avatar_panel.request_expression_for_reply(
                        reply)

            self._send_btn.configure(
                text="\u23f9 Stop", command=self._stop_chat_generation)
            self._run_in_thread("Thinking", _work, _done)
        except Exception:
            pass

    def _notify_chat(self, who, text):
        """Store the chat row FIRST (runs/chat.jsonl, via
        gui/chat.py log_chat_row), then show the same text in the
        Chat tab — the V11 notifications-into-chat pattern. The
        on-screen log is session-only and vanishes when the window
        closes; the jsonl row is the history. "Wren" maps to the
        "helper" speaker, "Heard"/"Owner" to "owner". A failed
        chat write still shows the message and says so plainly in
        the status bar — it is never silently dropped. Returns
        True when the row was written."""
        speaker = "helper" if who == "Wren" else "owner"
        try:
            ok = chatmod.log_chat_row(speaker, text)
        except Exception:
            ok = False
        self._append_chat(who, text)
        if not ok:
            self._set_status(
                "I could not write that message to the chat log — "
                "it is shown here, but it will not survive a "
                "restart.")
        return ok

    def _speak(self, text, after=None):
        """Speak a reply out loud in the background, when Voice is
        on — or when Eyes-free mode is effective (Stage 2 S0:
        eyes-free turns on spoken replies together with screen
        watch and look-and-talk; the Master switch still stops the
        eyes-free leg, see tools/switches.py). A speech failure
        is a status line, never a crash, and the text reply is
        already on screen. Uses the one shared Speaker (see
        __init__) so the avatar lips can read its .speaking flag;
        the lips start here and stop in _done, with the 200 ms
        sync tick and the estimated-duration fallback as braces
        so they can never cycle forever. after is an optional
        callable run on the main thread when the speech
        finishes — it runs only when speech actually started
        (when Voice is off, _speak returns before starting
        anything and after never runs). The letters voice offer
        uses it so the offer speaks after the reply finishes,
        never over it: the Speaker has no queue, so two
        _speak calls at once would talk over each other."""
        switches = switches_info.read_switches()
        if not switches.get("voice") and not eyes_free_active(switches):
            return
        if self._avatar_panel is not None:
            self._avatar_panel.set_speaking(True)
        if estimate_speak_ms is not None:
            self._speak_until_ms = (int(time.monotonic() * 1000)
                                    + estimate_speak_ms(len(text)))
        else:
            self._speak_until_ms = None
        speaker = self._speaker

        def _work():
            ok = speaker.speak_all(text)
            return ok, speaker.last_error

        def _done(ok, value):
            spoken, err = value
            if self._avatar_panel is not None:
                self._avatar_panel.set_speaking(False)
            if not spoken and err:
                self._set_status(err)
            if after is not None:
                try:
                    after()
                except Exception:
                    pass

        self._run_in_thread("Speaking", _work, _done)

    # -- Eyes-free voice navigation (Stage 3 S3-8) ----------------

    def handle_voice_nav(self, text):
        """Handle one voice-navigation command, when eyes-free
        is effective. Returns True when the turn was navigation
        (handled here, never sent to the brain) and False when
        it was a normal chat turn. "read that again", "next",
        "previous", "stop", "read everything", "what can I
        say" — every chat action reachable by voice alone, no
        precise gesture, no colour, no timer with no
        alternative required. The navigation reply is spoken
        through the same _speak gate as any reply; "stop"
        speaks nothing and just stops. Never raises."""
        try:
            from tools import blind_modes as blindmod
            switches = switches_info.read_switches()
            if not eyes_free_active(switches):
                return False
            nav = blindmod.voice_nav(
                text, list(getattr(self, "_chat_history", [])),
                getattr(self, "_voice_nav_index", -1))
            if nav is None:
                return False
            self._voice_nav_index = nav.get("index", -1)
            reply = nav.get("text") or ""
            if nav.get("action") == "stop":
                self._set_status("Stopped.")
                self._append_chat("Wren", reply)
                return True
            self._append_chat("Wren", reply)
            self._speak(reply)
            return True
        except Exception:
            return False

    def describe_controls(self):
        """Every Chat-tab control with its spoken label — what
        a screen reader (or Wren's own voice) says for each
        one. No mouse-only action: every control is reachable
        by Tab, and every button has a keyboard equivalent
        (Enter on Send, Return in the entry). The notebook
        tabs move with Ctrl+Tab. Returns a list of {"control",
        "label", "key"}. Never raises."""
        try:
            controls = [
                {"control": "chat_log",
                 "label": "Chat history, read-only. Say \"read "
                          "that again\", \"next\", or \"previous\" "
                          "to hear it.",
                 "key": "Tab to reach, arrow keys to scroll"},
                {"control": "chat_entry",
                 "label": "Message — type here, then press Enter "
                          "or Send.",
                 "key": "Tab then type, Enter to send"},
                {"control": "send_button",
                 "label": "Send — sends the message. While Wren "
                          "is thinking this button becomes Stop.",
                 "key": "Tab then Enter"},
                {"control": "listen_button",
                 "label": "Listen — listen for one spoken message.",
                 "key": "Tab then Enter"},
            ]
            try:
                for i in range(self.notebook.index("end")):
                    controls.append(
                        {"control": "tab_%d" % i,
                         "label": "Tab: %s"
                                  % self.notebook.tab(i, "text"),
                         "key": "Ctrl+Tab to move between tabs"})
            except Exception:
                pass
            return controls
        except Exception:
            return []

    def set_text_scale(self, factor):
        """Scale the interface text with the system font size
        (Stage 3 S3-8, eyes-free): tkinter's scaling factor,
        so text grows when the system font grows. Returns the
        factor set, or None when it could not be set. A factor
        of 1.0 is the system default."""
        try:
            factor = float(factor)
            if factor <= 0:
                return None
            self.root.tk.call("tk", "scaling", factor)
            return factor
        except Exception:
            return None

    # -- layout -------------------------------------------------------

    def _build(self):
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True)
        self._build_chat()
        self._build_letters()
        self._build_memory()
        self._build_tools()
        self._build_switches()
        self._build_models()
        self._build_projects()
        self._build_diagnostics()
        self._build_guide()
        self._build_live()
        self._build_review()
        self._build_licenses()
        self._build_donate()
        status = ttk.Label(self.root, textvariable=self._status_var,
                           relief="sunken", anchor="w")
        status.pack(fill="x", side="bottom")

    # -- Window colour (Theme) --------------------------------------

    def _apply_theme(self, color):
        """Recolour the whole window to ``color``.

        The root window, the ttk styles (frames, labels, the
        notebook and its tabs, buttons, entries) and every
        plain-tk widget in the window (text logs, lists, the
        canvases behind the scrollable tabs). Guarded piece by
        piece: a style or widget that will not take the colour
        is left alone, never a crash. A colour that makes text
        hard to read is the owner's call — it is applied as
        picked, never second-guessed.
        """
        self._theme_color = color
        try:
            self.root.configure(background=color)
        except Exception:
            pass
        try:
            style = ttk.Style()
            for element in ("TFrame", "TLabel", "TNotebook",
                            "TNotebook.Tab", "TLabelframe",
                            "TLabelframe.Label", "TCheckbutton",
                            "TRadiobutton", "TButton"):
                try:
                    style.configure(element, background=color)
                except Exception:
                    pass
            try:
                style.configure("TEntry", fieldbackground=color)
            except Exception:
                pass
        except Exception:
            pass
        # Plain-tk widgets carry their own background: walk the
        # whole window and recolour them (the walk also reaches
        # widgets built as locals, which no name list could).
        try:
            self._recolour_tree(self.root, color)
        except Exception:
            pass
        # The avatar frame follows the tab colour when the avatar
        # is Off, and stays near-black while showing — _tab_bg is
        # the tab colour, and the layout method owns that choice.
        self._tab_bg = color
        if getattr(self, "_avatar_frame", None) is not None:
            try:
                self._apply_avatar_layout()
            except Exception:
                pass
        # The Theme box swatch shows the colour just applied
        # (guarded: the box does not exist yet at startup).
        try:
            self._theme_refresh_label()
        except Exception:
            pass
        # The text follows the window when no text colour is
        # picked (black on light, white on dark); a saved pick
        # stays as picked. Guarded: the widgets do not exist
        # yet at startup.
        try:
            self._apply_text_color()
        except Exception:
            pass

    def _recolour_tree(self, widget, color):
        """Recolour one widget and everything inside it.

        Plain-tk widgets only (ttk widgets take their colour
        from the style, above). A widget marked
        ``_theme_keep_bg`` keeps its own colour: the blinking
        eye, the picture canvas, the drawing canvas, and the
        colour swatches themselves.
        """
        try:
            children = widget.winfo_children()
        except Exception:
            return
        for child in children:
            try:
                if getattr(child, "_theme_keep_bg", False):
                    pass
                elif isinstance(child, ttk.Widget):
                    pass
                elif "background" in child.keys():
                    child.configure(background=color)
            except Exception:
                pass
            self._recolour_tree(child, color)

    def _theme_refresh_label(self):
        """Show the current colour in the Theme box, if built."""
        swatch = getattr(self, "_theme_swatch", None)
        if swatch is not None:
            try:
                swatch.configure(bg=self._theme_color)
            except Exception:
                pass
        var = getattr(self, "_theme_current_var", None)
        if var is not None:
            var.set("Current: %s (%s)."
                    % (thememod.preset_name(self._theme_color),
                       self._theme_color))

    def _theme_set(self, color):
        """Save ``color`` and recolour the whole window to it."""
        ok, msg = thememod.save_theme(color)
        if not ok:
            messagebox.showinfo("Colour did not change", msg)
            self._set_status(msg)
            return
        self._apply_theme(color)
        self._theme_refresh_label()
        self._set_status(msg)

    def _theme_pick(self):
        """Open the standard colour picker and apply the pick."""
        try:
            from tkinter import colorchooser
        except Exception:
            msg = ("The colour picker is not available here — the "
                   "window keeps its current colour.")
            messagebox.showinfo("Colour picker", msg)
            self._set_status(msg)
            return
        try:
            _rgb, hex_value = colorchooser.askcolor(
                color=self._theme_color,
                title="Pick a window colour")
        except Exception as e:
            msg = ("The colour picker could not open (%s) — the "
                   "window keeps its current colour."
                   % e.__class__.__name__)
            messagebox.showinfo("Colour picker", msg)
            self._set_status(msg)
            return
        if not hex_value:
            return  # Cancelled: nothing changes.
        self._theme_set(hex_value)

    def _theme_reset(self):
        """Return the window colour to the default grey."""
        ok, msg = thememod.reset_theme()
        if not ok:
            messagebox.showinfo("Colour did not change", msg)
            self._set_status(msg)
            return
        color, _note = thememod.load_theme()
        self._apply_theme(color)
        self._theme_refresh_label()
        self._set_status(msg)

    # -- Text colour (Theme, Nov 14): the same shape as the
    # window colour, one setting not a switch. The pick lives
    # in self/theme.json beside the window colour; with no
    # pick the text follows the window (black on light, white
    # on dark). It colours the main reading/writing text: the
    # chat log and the input row (entry + its "Message:"
    # label), and nothing else.

    def _effective_text_color(self):
        """The text colour to use right now: the saved pick
        when there is one, else black on a light window and
        white on a dark one."""
        pick = getattr(self, "_text_color_pick", None)
        if pick:
            return pick
        return thememod.default_text_color(
            getattr(self, "_theme_color", thememod.DEFAULT_COLOR))

    def _apply_text_color(self, color=None):
        """Colour the chat log and the input row.

        Guarded: the widgets do not exist yet at startup, and
        a widget that will not take the colour is left alone,
        never a crash.
        """
        color = color or self._effective_text_color()
        self._text_color = color
        try:
            log = getattr(self, "chat_log", None)
            if log is not None:
                log.configure(foreground=color)
        except Exception:
            pass
        try:
            style = ttk.Style()
            style.configure("Chat.TEntry", foreground=color)
            style.configure("Chat.TLabel", foreground=color)
        except Exception:
            pass
        try:
            self._text_color_refresh_label()
        except Exception:
            pass

    def _text_color_refresh_label(self):
        """Show the current text colour in the Text colour box,
        if built."""
        swatch = getattr(self, "_text_color_swatch", None)
        if swatch is not None:
            try:
                swatch.configure(bg=self._text_color)
            except Exception:
                pass
        var = getattr(self, "_text_color_current_var", None)
        if var is not None:
            pick = getattr(self, "_text_color_pick", None)
            if pick:
                var.set("Current: %s (your pick)." % pick)
            else:
                var.set("Current: %s (follows the window colour)."
                        % self._text_color)

    def _text_color_set(self, color):
        """Save ``color`` as the text colour and apply it."""
        ok, msg = thememod.save_text_color(color)
        if not ok:
            messagebox.showinfo("Colour did not change", msg)
            self._set_status(msg)
            return
        self._text_color_pick = color
        self._apply_text_color(color)
        self._text_color_refresh_label()
        self._set_status(msg)

    def _text_color_pick(self):
        """Open the standard colour picker and apply the pick."""
        try:
            from tkinter import colorchooser
        except Exception:
            msg = ("The colour picker is not available here — the "
                   "text keeps its current colour.")
            messagebox.showinfo("Colour picker", msg)
            self._set_status(msg)
            return
        try:
            _rgb, hex_value = colorchooser.askcolor(
                color=self._effective_text_color(),
                title="Pick a text colour")
        except Exception as e:
            msg = ("The colour picker could not open (%s) — the "
                   "text keeps its current colour."
                   % e.__class__.__name__)
            messagebox.showinfo("Colour picker", msg)
            self._set_status(msg)
            return
        if not hex_value:
            return  # Cancelled: nothing changes.
        self._text_color_set(hex_value)

    def _text_color_reset(self):
        """Clear the text-colour pick: the text follows the
        window colour again."""
        ok, msg = thememod.reset_text_color()
        if not ok:
            messagebox.showinfo("Colour did not change", msg)
            self._set_status(msg)
            return
        self._text_color_pick = None
        self._apply_text_color()
        self._text_color_refresh_label()
        self._set_status(msg)

    def _tab(self, title):
        frame = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(frame, text=title)
        return frame

    # -- Chat ---------------------------------------------------------

    def _build_chat(self):
        f = self._tab("Chat")
        self._chat_tab = f
        try:
            self._tab_bg = (ttk.Style().lookup("TFrame", "background")
                            or "#d9d9d9")
        except Exception:
            self._tab_bg = "#d9d9d9"
        # -- Size row (full width, OUTSIDE the avatar column, so it
        # stays visible in all three states). The hands-free
        # controls have their OWN row below (they did not fit in
        # this row at the default window width — the button was
        # squeezed to 1 px). --
        self.avatar_size_row = ttk.Frame(f)
        self.avatar_size_row.pack(fill="x")
        # The blinking eye (V15, fixed standard header icon):
        # a single mechanical robot eye, always on, no switch,
        # no choice. It blinks like a shutter every ~3.4s, shows
        # a cyan ring while listening, glances while thinking,
        # and pulses while speaking. The pieced full-body avatar
        # below is separate; this eye is the header icon.
        try:
            self._eye = eyemod.LiveEye(
                self.avatar_size_row, 48, 48,
                get_state=self._eye_state)
            self._eye.canvas.pack(side="left", padx=(0, 6))
            # The eye draws on its own colour: the theme walk
            # leaves it alone.
            self._eye.canvas._theme_keep_bg = True
        except Exception:
            self._eye = None
        ttk.Label(self.avatar_size_row, text="Avatar:").pack(side="left")
        self.avatar_size_btns = {}
        for size in ("big", "half", "off"):
            btn = ttk.Button(
                self.avatar_size_row, text=size.title(),
                command=lambda s=size: self._set_avatar_size(s))
            btn.pack(side="left", padx=2)
            self.avatar_size_btns[size] = btn
        # Original/New (V37): which body the avatar shows, beside
        # the size buttons. The labels are Bunny's exact words,
        # in her order — "Original" (the original Signal Wren
        # body) then "New" (the new body, the default).
        ttk.Label(self.avatar_size_row, text="Look:").pack(
            side="left", padx=(10, 0))
        self.avatar_variant_btns = {}
        for label, variant in (("Original", "signal"), ("New", "new")):
            btn = ttk.Button(
                self.avatar_size_row, text=label,
                command=lambda v=variant: self._set_avatar_variant(v))
            btn.pack(side="left", padx=2)
            self.avatar_variant_btns[variant] = btn
        ttk.Label(
            self.avatar_size_row,
            text="Big 3/4, Half 1/2, Off full chat.").pack(
                side="left", padx=6)
        # -- Hands-free controls (V5 base): their OWN row, NOT the
        # size row and NOT the input row — in Big the chat column
        # is 1/4 wide and four input-row buttons would not fit, and
        # the size row is already full at the default width. --
        self.handsfree_row = ttk.Frame(f)
        self.handsfree_row.pack(fill="x")
        ttk.Label(self.handsfree_row,
                  text="Hands-free silence:").pack(side="left",
                                                   padx=(0, 2))
        self.handsfree_mode_var = tk.StringVar(
            value=voicemod.handsfree_mode())
        self._handsfree_radios = []
        for mode in ("5s", "7s"):
            rb = ttk.Radiobutton(
                self.handsfree_row, text=mode,
                variable=self.handsfree_mode_var, value=mode,
                command=self._on_handsfree_mode_change)
            rb.pack(side="left")
            self._handsfree_radios.append(rb)
        self.handsfree_btn = ttk.Button(
            self.handsfree_row, text="Hands-free",
            command=self._toggle_handsfree)
        self.handsfree_btn.pack(side="left", padx=6)
        # Speak (V36, Nov 18): the voice switch on the Chat tab,
        # beside the other voice controls — the owner could not
        # find it in the Switches tab. The button IS the control:
        # press to turn spoken replies on, press again to turn
        # them off. The label shows the state, like Hands-free
        # ("Speak" / "Stop speaking"). It flips ONLY the voice
        # switch (spoken replies) — it never starts or stops
        # listening or hands-free; those are their own buttons
        # and their sessions are untouched.
        self.speak_btn = ttk.Button(
            self.handsfree_row, text="Speak",
            command=self._toggle_speak)
        self.speak_btn.pack(side="left", padx=6)
        self._set_speak_btn()
        # Avatar motion also lives here, on the Chat tab, so it is
        # found without going to the Switches tab (the owner could
        # not find it there). NOT its own row — a new row eats
        # chat height (the layout floor guards it) — and NOT the
        # size row, which is already full at the default width.
        # One checkbox, the same switch as the Switches tab: the
        # two stay in step through _apply_avatar_layout /
        # _refresh_switches.
        self.avatar_motion_var = tk.BooleanVar(
            value=bool(switches_info.read_switches().get(
                "avatar_motion")))
        self.avatar_motion_check = ttk.Checkbutton(
            self.handsfree_row, text="Avatar motion",
            variable=self.avatar_motion_var,
            command=self._toggle_avatar_motion)
        self.avatar_motion_check.pack(side="left", padx=(12, 2))
        # Always-listening voice mode (V21): the button IS the
        # control — press to turn it on, press again to turn it
        # off. No switch. The label is the owner's own words
        # for it, and the short note beside it says best with
        # headphones. Same row as the rest of hands-free, never
        # its own row — a new row eats chat height (the layout
        # floor guards it).
        self.always_listening_btn = ttk.Button(
            self.handsfree_row, text=almod.BUTTON_TEXT,
            command=self._toggle_always_listening)
        self.always_listening_btn.pack(side="left", padx=(12, 2))
        self.always_listening_note = ttk.Label(
            self.handsfree_row, text=almod.HEADPHONES_NOTE)
        self.always_listening_note.pack(side="left")
        # -- Proactive row (V15): the morning briefing, on
        # demand. "Brief me" asks for the briefing (never
        # automatic). Parked thoughts release straight into
        # chat at a real pause on their own — there is no
        # "Show thought" button any more (Bunny, Nov 13
        # ~21:44: it made the thoughts seem fake and forced).
        # --
        self._proactive_row = ttk.Frame(f)
        self._proactive_row.pack(fill="x")
        ttk.Button(self._proactive_row, text="Brief me",
                   command=self._brief_me).pack(side="left", padx=2)
        # -- Body: column 0 = chat, column 1 = avatar. Both frames
        # have propagation OFF for their own inner manager (grid
        # for the chat frame, pack for the avatar frame), so the
        # cell size comes from the grid weights alone — a wide
        # Text widget must never drive a column wide. Plain
        # weights, no uniform group. --
        self._chat_body = ttk.Frame(f)
        self._chat_body.pack(fill="both", expand=True, pady=(6, 0))
        self._chat_frame = ttk.Frame(self._chat_body)
        # grid_propagate(False) — NOT pack_propagate: the chat
        # frame's children are GRID-managed, and only
        # grid_propagate stops their requested sizes (the 900 px
        # hint wraplength, the log) from driving the frame's
        # requested width and starving the avatar column. With
        # it off the cell size comes from the grid weights alone.
        self._chat_frame.grid_propagate(False)
        self._chat_frame.grid(row=0, column=0, sticky="nsew")
        # tk.Frame (not ttk) so the background can be set directly:
        # #080709 while showing, the tab colour when Off, so the
        # 1 px sliver a gridded column always keeps is invisible.
        # Its child (the panel canvas) is PACK-managed, so
        # pack_propagate(False) is the right call here.
        self._avatar_frame = tk.Frame(self._chat_body, bg=self._tab_bg)
        self._avatar_frame.pack_propagate(False)
        self._avatar_frame.grid(row=0, column=1, sticky="nsew")
        self._chat_body.columnconfigure(0, weight=1)
        self._chat_body.columnconfigure(1, weight=0)
        self._chat_body.rowconfigure(0, weight=1)
        self._chat_body.bind("<Configure>",
                             lambda _e: self._on_chat_body_resize())
        # -- Chat widgets, inside the chat frame. The log is width=1
        # AND height=1: it takes whatever space the weights give
        # it and never forces its column wider when the tab is
        # short. The entry row and the hint are NOT in this frame:
        # in Big the chat column is only ~1/4 of the window, so
        # an entry sharing it with the Send and Listen buttons
        # was ~52 px wide — unusable for typing. They live in
        # their own full-width rows below the split instead, so
        # the entry is wide in every size and the log keeps the
        # height the split gives it. The log itself carries NO
        # label row: it is read-only output (state disabled),
        # named by the Chat tab, and a label row would cost the
        # 16 px the chat-height floor needs (test_chat_layout,
        # 480 px floor — a label row measured 464 px). The entry
        # below it ("Message:") is the labelled input. --
        self.chat_log = tk.Text(self._chat_frame, wrap="word",
                                state="disabled", width=1, height=1)
        scroll = ttk.Scrollbar(self._chat_frame,
                               command=self.chat_log.yview)
        self.chat_log.configure(yscrollcommand=scroll.set)
        self.chat_log.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self._chat_frame.columnconfigure(0, weight=1)
        self._chat_frame.rowconfigure(0, weight=1)
        # -- Entry row (full window width, below the split). The
        # entry takes the leftover width after the two buttons,
        # so typing has real room in Big as well as Half/Off. --
        self._entry_frame = ttk.Frame(f)
        self._entry_frame.pack(fill="x", pady=(6, 0))
        # "Message:" names the entry for keyboard/screen-reader
        # users (S0) — the box itself had no visible label.
        # The label and the entry carry the Chat styles, so the
        # text-colour picker colours this row and nothing else.
        ttk.Label(self._entry_frame, text="Message:",
                  style="Chat.TLabel").pack(
            side="left", padx=(0, 4))
        self.chat_entry = ttk.Entry(self._entry_frame,
                                    style="Chat.TEntry")
        self.chat_entry.pack(side="left", fill="x", expand=True)
        self.chat_entry.bind("<Return>", lambda _e: self._send_chat())

        # Hands-free typing guard (Q10): any keypress in the entry
        # tells the loop the owner is typing, so a live partial
        # never wipes typed text and the silence timer restarts.
        # add="+" keeps the <Return> binding above intact.
        self.chat_entry.bind("<Key>", self._handsfree_entry_typed,
                             add="+")
        send = ttk.Button(self._entry_frame, text="Send",
                          command=self._send_chat)
        send.pack(side="left", padx=(4, 0))
        # While a generation is running this button becomes
        # "Stop" (see _send_chat): pressing it stops the brain
        # instead of sending a second turn on top of it.
        self._send_btn = send
        self.listen_btn = ttk.Button(self._entry_frame, text="Listen",
                                     command=self._listen_once)
        self.listen_btn.pack(side="left", padx=(4, 0))
        # Attach (V26): post a picture or a file to chat — Wren
        # looks at it / reads it, inline in chat.
        self.attach_btn = ttk.Button(self._entry_frame, text="Attach…",
                                     command=self._attach_file_dialog)
        self.attach_btn.pack(side="left", padx=(4, 0))
        # Hint: ONE short line only, full width so it never wraps
        # into a tall block in Big. The old 217-character note
        # wrapped into a tall block (162 px in Big, where the chat
        # column is only ~240 px wide) and ate the message list —
        # the V11 squeeze: fixed-height text below the log shrinks
        # the chat instead of the other way round. The detail it
        # used to carry already lives elsewhere: Listen needing
        # Voice on, a microphone and the offline voice model is
        # the Voice switch's explanation on the Switches tab, and
        # a no-brain reply is plain words in the chat itself
        # ("no brain is loaded, you have to load an LLM", V40.7
        # — no bracketed label). So this line stays short enough
        # to wrap to at most two lines even in Big.
        self._hint_frame = ttk.Frame(f)
        self._hint_frame.pack(fill="x")
        self.chat_hint = ttk.Label(
            self._hint_frame,
            text="Speak reads replies aloud; Voice and Listen live "
                 "on the Switches tab.",
            wraplength=900, justify="left")
        self.chat_hint.pack(side="left", fill="x")
        # The waiting line (Nov 22, Bunny's queue): how many
        # messages are waiting while Wren is busy — plain,
        # always visible, empty when nothing waits. It lives in
        # the hint row, not the chat log frame, so the
        # label-free chat log stays label-free. Short by
        # design, so the hint row never grows taller.
        self._queue_label = ttk.Label(
            self._hint_frame, textvariable=self._queue_label_var,
            style="Chat.TLabel")
        self._queue_label.pack(side="right")
        self._append_chat("Wren", "Hello — ask anything, or use the "
                          "other tabs for tools, memory, and projects.")
        self._apply_avatar_layout()

    # -- Avatar panel (Chat tab) ------------------------------------

    def _avatar_size(self):
        """The stored avatar size ("big" / "half" / "off").
        Unknown or missing values fall back to "half"."""
        try:
            size = switches_info.read_switches().get("avatar_size")
        except Exception:
            size = "half"
        return size if size in ("big", "half", "off") else "half"

    def _set_avatar_size(self, size):
        """The segmented row: writes the avatar switch AND the
        stored size together (one atomic write), then re-lays out.
        Invalid size falls back to "half". When Pillow is missing
        the avatar still shows, as a still image (see the compat
        loader), so picking Big/Half works — the layout announces
        the still-image message once, it is not refused here."""
        size = size if size in ("big", "half", "off") else "half"
        if size != "off" and not self._avatar_available:
            # No panel at all (not even the still fallback — the
            # resting frames are missing too). A different failure
            # from missing Pillow, so a different plain line.
            self._set_status("The avatar could not be shown — "
                             "the chat stays full screen.")
            return
        if not switches_info.set_avatar_pair(size != "off", size):
            self._set_status("I could not save the avatar size — "
                             "nothing changed.")
            return
        self._apply_avatar_layout()

    def _avatar_variant(self):
        """The stored avatar variant ("new" / "signal").
        Unknown or missing values fall back to "new"."""
        try:
            variant = switches_info.read_switches().get("avatar_variant")
        except Exception:
            variant = "new"
        return variant if variant in ("new", "signal") else "new"

    def _set_avatar_variant(self, variant):
        """The Original/New segmented row: writes the stored
        variant, then flips the avatar live — the live panel swaps
        its renderer in place; the still-image fallback needs a
        panel rebuild for its pre-rendered frame. Invalid values
        fall back to "new". A failed save leaves the avatar as
        it was."""
        variant = variant if variant in ("new", "signal") else "new"
        if not switches_info.set_avatar_variant(variant):
            self._set_status("I could not save the avatar look — "
                             "nothing changed.")
            return
        panel = self._avatar_panel
        if panel is not None and not getattr(panel, "is_static", False):
            try:
                panel.set_variant(variant)
            except Exception:
                pass
        elif panel is not None:
            # Still-image fallback: a new frame needs a rebuild.
            width = self._avatar_fit_width() or panel.width
            self._rebuild_avatar_panel(width)
        self._apply_avatar_layout()

    def _vision_mode(self):
        """The stored vision mode ("pictures" / "realtime").
        Unknown or missing values fall back to "pictures"."""
        try:
            from tools import switches as switches_mod
            return switches_mod.vision_mode(
                switches_info.read_switches())
        except Exception:
            return "pictures"

    def _set_vision_mode(self, mode):
        """The Pictures/Real-time segmented row: writes the
        stored mode, then starts or stops what the mode needs.
        Flipping to Real-time bundles on what it needs
        (look-and-talk, the camera, the screen, an engine
        when none is on, the people tracker) and holds the
        vision-model server while the vision model is on;
        flipping back to Pictures turns nothing off and
        releases the server. The first Real-time flip
        explains itself once in chat. A failed save leaves
        the mode as it was. Never raises."""
        mode = mode if mode in ("pictures", "realtime") \
            else "pictures"
        try:
            ok, msg = switches_info.set_vision_mode(mode)
        except Exception:
            ok, msg = False, ""
        if not ok:
            self._set_status(msg or "Vision mode did not change.")
            return
        self._refresh_vision_mode_row()
        if mode == "realtime":
            self._explain_realtime_once()
        self._vision_server_sync()
        self._set_vision_status()
        # The halves start at once, not on the next minute
        # tick — the flip is a deliberate act, and the mode
        # should be live now. Both drivers are guarded and
        # idempotent, so calling them here is the same as
        # the tick calling them, only sooner.
        try:
            self._look_tick()
        except Exception:
            pass
        try:
            self._screen_tick()
        except Exception:
            pass
        if msg:
            # The bundling announcement names what came on
            # and why — it goes in chat too, so she hears it,
            # not just on the status line.
            try:
                self._notify_chat("Wren", msg)
            except Exception:
                pass

    def _refresh_vision_mode_row(self):
        """The Vision mode row's pressed states follow the
        stored mode — the same shape as the Original/New
        row. Never raises — a missing row is a no-op."""
        try:
            mode = self._vision_mode()
            for value, btn in getattr(
                    self, "_vision_mode_btns", {}).items():
                try:
                    btn.state(["pressed"] if value == mode
                              else ["!pressed"])
                except Exception:
                    pass
        except Exception:
            pass

    def _stream_replies(self):
        """The stored stream-replies mode ("auto" / "on" /
        "off"). Unknown or missing values fall back to
        "auto"."""
        try:
            mode = switches_info.read_switches().get(
                "stream_replies", "auto")
        except Exception:
            return "auto"
        return mode if mode in ("auto", "on", "off") else "auto"

    def _set_stream_replies(self, mode):
        """The Auto/On/Off segmented row: writes the stored
        mode. A failed save leaves the mode as it was. Never
        raises."""
        mode = mode if mode in ("auto", "on", "off") else "auto"
        try:
            ok, msg = switches_info.set_stream_replies(mode)
        except Exception:
            ok, msg = False, ""
        if not ok:
            self._set_status(msg or "Stream replies did not change.")
            return
        self._refresh_stream_replies_row()

    def _refresh_stream_replies_row(self):
        """The Stream replies row's pressed states follow the
        stored mode — the same shape as the Vision mode row.
        Never raises — a missing row is a no-op."""
        try:
            mode = self._stream_replies()
            for value, btn in getattr(
                    self, "_stream_replies_btns", {}).items():
                try:
                    btn.state(["pressed"] if value == mode
                              else ["!pressed"])
                except Exception:
                    pass
        except Exception:
            pass

    def _explain_realtime_once(self):
        """The first Real-time flip explains itself once, in
        plain words, in chat — what the mode does, that the
        camera and screen are watched continuously, that a
        told name is remembered only for this session, and
        that flipping back to Pictures stops it. A marker
        file in self/ remembers it was said. Never raises."""
        try:
            marker = BASE / "self" / ".vision_realtime_explained"
            if marker.exists():
                return
            self._notify_chat(
                "Wren",
                ("Real-time vision is on — I am watching the "
                 "screen and the camera continuously now, and I "
                 "will speak up when something changes or "
                 "someone comes into the room. If someone new "
                 "appears I will ask who they are, and I will "
                 "remember their name only for this session — "
                 "when the session ends I forget the face. "
                 "Flip Vision mode back to Pictures any time "
                 "to stop watching like this."))
            try:
                marker.write_text("explained\n", encoding="utf-8")
            except OSError:
                pass
        except Exception:
            pass

    def _vision_server_sync(self):
        """Reconcile the held vision-model server with the
        current effective state (Nov 28, V40.2): hold the
        seer while real-time vision is effectively running
        AND the vision model is on AND a model is on disk;
        release it otherwise. Idempotent — a flip that
        touches no vision state is a no-op, the same shape
        as _maybe_start_daemon. The start runs in a worker
        thread (a model load takes seconds) and a failed
        start degrades to built-in-only vision with a plain
        status line, never a gate. Never raises."""
        try:
            from tools import switches as switches_mod
            sw = switches_info.read_switches()
            want = switches_mod.realtime_active(sw) \
                and bool(sw.get("vision_vlm"))
            if want:
                try:
                    from tools import room_vision as rvmod
                    on_disk = rvmod.vlm_model_on_disk()
                except Exception:
                    on_disk = False
                want = want and on_disk
            if want and self._vision_server is None:
                def _start():
                    try:
                        from tools import brain
                        held = brain.hold_vision_server()
                    except Exception:
                        held = {"ok": False,
                                "error": "the vision model could "
                                         "not be started."}
                    try:
                        self.root.after(
                            0,
                            lambda: self._vision_server_started(held))
                    except Exception:
                        pass
                try:
                    import threading
                    threading.Thread(target=_start,
                                     daemon=True).start()
                except Exception:
                    pass
            elif not want and self._vision_server is not None:
                try:
                    from tools import brain
                    brain.release_vision_server(self._vision_server)
                except Exception:
                    pass
                self._vision_server = None
        except Exception:
            pass

    def _vision_server_started(self, held):
        """The resident seer's start landed (main thread):
        keep the hold when the mode still wants it, or
        release it when the owner already flipped away —
        a start that lands late must never hold a server
        for a mode that is off. A failed start says so
        plainly on the status line: real-time runs on
        built-in vision instead. Never raises."""
        try:
            if isinstance(held, dict) and held.get("ok"):
                try:
                    from tools import switches as switches_mod
                    sw = switches_info.read_switches()
                    still_want = switches_mod.realtime_active(sw) \
                        and bool(sw.get("vision_vlm"))
                except Exception:
                    still_want = False
                if still_want:
                    self._vision_server = held
                else:
                    try:
                        from tools import brain
                        brain.release_vision_server(held)
                    except Exception:
                        pass
                    self._vision_server = None
            else:
                self._vision_server = None
                err = (held or {}).get("error") or \
                    "the vision model could not be started."
                self._set_status(
                    "Real-time vision is on, but %s Built-in "
                    "vision describes what it sees instead."
                    % err)
        except Exception:
            pass

    def _vision_status_line(self):
        """The vision state in one plain line for the status
        line: the mode, which halves are running, and which
        engine describes. No "reduced" tier (Nov 28 — Q5):
        a half that cannot run is named, never tiered.
        Never raises."""
        try:
            from tools import switches as switches_mod
            sw = switches_info.read_switches()
            mode = switches_mod.vision_mode(sw)
            if mode != "realtime":
                return "Vision mode: Pictures — one picture at a time."
            if not sw.get("master", True):
                return ("Vision mode: Real-time, but the Master "
                        "switch is off — nothing is watching.")
            halves = switches_mod.vision_halves(sw)
            if not switches_mod.realtime_active(sw):
                return ("Vision mode: Real-time, but no vision "
                        "engine is on — pictures instead. Turn a "
                        "vision engine on to watch live.")
            running = []
            if halves.get("camera"):
                running.append("camera")
            if halves.get("screen"):
                running.append("screen")
            if not running:
                return ("Vision mode: Real-time, but neither half "
                        "is running — turn the camera or Screen "
                        "watch on.")
            # The engine is the vision model only when its
            # switch is on AND a model is actually on disk;
            # a switch on with no model on disk means
            # built-in describes, and the line says so plainly
            # (§3: "no vision model — ... pictures mode still
            # works" is the draft; the decided shape is
            # built-in-only with the plain reason).
            vlm_wanted = bool(sw.get("vision_vlm"))
            vlm_on_disk = False
            if vlm_wanted:
                try:
                    from tools import room_vision as rvmod
                    vlm_on_disk = bool(rvmod.vlm_model_on_disk())
                except Exception:
                    vlm_on_disk = False
            if vlm_wanted and vlm_on_disk:
                engine = "the vision model"
                note = ""
            elif vlm_wanted:
                engine = "built-in vision"
                note = " No vision model is on disk."
            else:
                engine = "built-in vision"
                note = ""
            # §3 — on a machine where the parallel gate allows
            # it, the status says plainly to turn Parallel-watch
            # on for talk-while-watching. The gate is the
            # together rule: two-model on, and enough free RAM
            # for both models at once. Flipping parallel-watch
            # on without two-model does nothing, so no
            # recommendation then; and when parallel-watch (or
            # parallel-all) is already on, there is nothing to
            # recommend.
            if not twomod.parallel_enabled(sw, "watch") \
                    and bool(sw.get("two_model")):
                try:
                    from tools import seeing_loop as seemod
                    free = seemod._free_ram_bytes()
                    if free is not None and free >= \
                            seemod.TOGETHER_FREE_RAM_FLOOR_BYTES:
                        note += (" Turn Parallel-watch on for "
                                 "talk-while-watching.")
                except Exception:
                    pass
            return ("Vision mode: Real-time — watching live "
                    "(%s), described by %s.%s"
                    % (" + ".join(running), engine, note))
        except Exception:
            return "Vision mode: Pictures — one picture at a time."

    def _set_vision_status(self):
        """Put the vision line on the status line, once per
        change — the status line is overwritten by
        everything, so this only speaks when the vision
        state actually changed. Never raises."""
        try:
            line = self._vision_status_line()
            if line != getattr(self, "_vision_status_shown", ""):
                self._vision_status_shown = line
                self._set_status(line)
        except Exception:
            pass

    def _set_speak_btn(self):
        """The Speak button label follows the voice switch:
        "Speak" when off, "Stop speaking" when on (like
        Hands-free: "Hands-free" / "Stop hands-free"). Called
        at build and from _refresh_switches, so the button
        stays in step when the switch changes on the Switches
        tab too. Never raises — a missing button is a no-op."""
        btn = getattr(self, "speak_btn", None)
        if btn is None:
            return
        try:
            on = bool(switches_info.read_switches().get("voice"))
        except Exception:
            on = False
        try:
            btn.configure(text="Stop speaking" if on else "Speak")
        except Exception:
            pass

    def _toggle_speak(self):
        """The Chat-tab Speak button: flips ONLY the voice switch
        (spoken replies). The button IS the control — the label
        shows the state, like Hands-free. It never starts or
        stops listening or hands-free; those are their own
        buttons and their sessions are untouched. A failed save
        leaves the label as it was."""
        try:
            value = not bool(
                switches_info.read_switches().get("voice"))
        except Exception:
            value = True
        ok, msg = switches_info.set_switch("voice", value)
        if not ok:
            self._set_status(msg or "Speak did not change.")
            return
        self._set_speak_btn()
        self._refresh_switches()
        self._set_status(msg if msg else "Speak is now %s."
                         % ("ON" if value else "OFF"))

    def _toggle_avatar_motion(self):
        """The Chat-tab motion checkbox: the same switch as the
        Switches tab, flipped from beside the avatar. Writes the
        switch, refreshes the Switches-tab checkbox to match, and
        re-lays out so the panel gets the new motion state at
        once. A failed save puts the checkbox back."""
        var = getattr(self, "avatar_motion_var", None)
        if var is None:
            return
        value = bool(var.get())
        ok, msg = switches_info.set_switch("avatar_motion", value)
        if not ok:
            var.set(not value)
            self._set_status(msg or "Avatar motion did not change.")
            return
        # The bundling announcement already names the switch and
        # its state — it IS the status line when the avatar came
        # on with it; otherwise the plain line.
        self._set_status(msg if msg else "Avatar motion is now %s."
                         % ("ON" if value else "OFF"))
        self._refresh_switches()
        self._apply_avatar_layout()

    def _apply_avatar_layout(self):
        """Read the switch + stored size, set the column weights,
        the size-button states and the avatar frame background,
        then hand the panel its on/motion state and fit it. When
        Pillow is missing the avatar still shows, as a still
        image (the compat fallback) — the chat does NOT go full
        screen for this reason, and the stored switch is left
        alone (installing Pillow later brings the moving avatar
        back)."""
        current = switches_info.read_switches()
        # Never a silent downgrade: if the avatar switch is ON but
        # only the still fallback is showing, say so plainly the
        # first time the layout runs — the owner should never open
        # Wren to a still avatar with no explanation.
        if current.get("avatar") and self._avatar_static \
                and not self._avatar_missing_announced:
            self._avatar_missing_announced = True
            self._set_status(_AVATAR_NEEDS_PILLOW)
        size, chat_w, avatar_w = avatar_layout(
            self._avatar_size(),
            current.get("avatar") and self._avatar_available)
        self._chat_body.grid_columnconfigure(0, weight=chat_w)
        self._chat_body.grid_columnconfigure(1, weight=avatar_w)
        for name, btn in self.avatar_size_btns.items():
            try:
                btn.state(["pressed"] if name == size
                          else ["!pressed"])
            except Exception:
                pass
        # The Original/New buttons stay in step the same way.
        for name, btn in getattr(self, "avatar_variant_btns", {}).items():
            try:
                btn.state(["pressed"] if name == self._avatar_variant()
                          else ["!pressed"])
            except Exception:
                pass
        showing = size != "off"
        if showing:
            self._avatar_frame.configure(bg="#080709")
            if self._avatar_panel is None and self._avatar_available:
                width = self._avatar_fit_width() or 250
                self._create_avatar_panel(width)
        else:
            self._avatar_frame.configure(bg=self._tab_bg)
        self.root.update_idletasks()
        self._update_chat_wraplengths()
        # Keep the Chat-tab motion checkbox in step with the
        # stored switch, whichever tab flipped it — the panel
        # gets its motion from the same read below.
        motion_var = getattr(self, "avatar_motion_var", None)
        if motion_var is not None:
            try:
                motion_var.set(bool(current.get("avatar_motion")))
            except Exception:
                pass
        if self._avatar_panel is not None:
            self._avatar_panel.set_avatar_on(showing)
            self._avatar_panel.set_motion(bool(
                switches_info.read_switches().get("avatar_motion")))
        if showing:
            self._fit_avatar_panel()

    def _avatar_fit_width(self):
        """The panel width for the current window: the avatar column
        width (less a margin), height-bound by the tab height — the
        puppet is tall (1120x2240, ~1:2), so tab height binds, not
        column width — clamped to [80, 600]. None while the window
        has not been laid out yet."""
        try:
            col_w = self._avatar_frame.winfo_width()
            body_h = self._chat_body.winfo_height()
        except Exception:
            return None
        if col_w <= 1 or body_h <= 1:
            return None
        width = min(col_w - 12, int((body_h - 12) * 1120 / 2240))
        return max(80, min(600, width))

    def _create_avatar_panel(self, width):
        """Build the panel at ``width`` and pack its canvas centred
        in the avatar frame. A failure here (Pillow gone mid-run)
        falls back to the still-image panel first — only if that
        fails too does the avatar go unavailable, never a broken
        Chat tab."""
        try:
            panel = AvatarPanel(self._avatar_frame, width=int(width),
                                variant=self._avatar_variant())
        except Exception:
            panel = None
            if _StaticAvatarPanel is not None:
                try:
                    frames_dir = (rest_frames_dir(
                        self._avatar_variant())
                        if rest_frames_dir is not None else None)
                    panel = _StaticAvatarPanel(
                        self._avatar_frame, width=int(width),
                        frames_dir=frames_dir)
                    self._avatar_static = True
                    self._set_status(_AVATAR_NEEDS_PILLOW)
                except Exception:
                    panel = None
            if panel is None:
                self._avatar_available = False
                self._set_status(
                    "The avatar could not be drawn — the chat stays "
                    "full screen.")
                return
        self._avatar_panel = panel
        panel.canvas.pack(expand=True)

    def _rebuild_avatar_panel(self, width):
        """Rebuild the panel at a new width, re-applying the
        speaking/listening state at once so a resize never leaves
        the lips or the listening pause behind."""
        old = self._avatar_panel
        speaking = self._avatar_last_speaking
        listening = self._avatar_last_listening
        self._avatar_panel = None
        try:
            old.stop()
            old.canvas.destroy()
        except Exception:
            pass
        self._create_avatar_panel(width)
        if self._avatar_panel is not None:
            self._avatar_panel.set_avatar_on(True)
            self._avatar_panel.set_motion(bool(
                switches_info.read_switches().get("avatar_motion")))
            if speaking:
                self._avatar_panel.set_speaking(True)
            if listening:
                self._avatar_panel.set_listening(True)

    def _fit_avatar_panel(self):
        """Rebuild the panel (new width) only when the fitting width
        has moved by more than 12 px — rebuilding on every pixel of
        a drag would churn."""
        self._avatar_fit_after_id = None
        if self._avatar_panel is None:
            return
        width = self._avatar_fit_width()
        if width is None:
            return
        if abs(width - self._avatar_panel.width) > 12:
            self._rebuild_avatar_panel(width)

    def _on_chat_body_resize(self):
        """Debounced 250 ms resize fit + wraplength update."""
        if self._avatar_fit_after_id is not None:
            try:
                self.root.after_cancel(self._avatar_fit_after_id)
            except Exception:
                pass
        self._avatar_fit_after_id = self.root.after(
            250, self._fit_avatar_panel)
        self._update_chat_wraplengths()

    def _update_chat_wraplengths(self):
        """The hint label's wraplength follows the hint row's
        actual width (full window width, below the split) — only
        re-set when it moved by more than 10 px, to avoid
        Configure-loop churn. Falls back to the chat frame when
        the hint row does not exist yet, and never raises."""
        try:
            frame = getattr(self, "_hint_frame", None)
            w = frame.winfo_width() if frame is not None \
                else self._chat_frame.winfo_width()
        except Exception:
            return
        if w <= 1:
            return
        target = max(200, w - 16)
        if abs(target - self._chat_wrap_last) > 10:
            self._chat_wrap_last = target
            try:
                self.chat_hint.configure(wraplength=target)
            except Exception:
                pass

    def _avatar_sync_push(self):
        """Push the real TTS / listening state into the panel,
        change-gated: set_speaking renders a frame, so calling it
        every tick while speaking would recompose for no reason.
        The estimated-duration fallback stops the lips if the
        speaker ever claims to speak past its estimate."""
        if self._avatar_panel is None:
            return
        now_ms = int(time.monotonic() * 1000)
        speaking = bool(getattr(self._speaker, "speaking", False))
        if (speaking and self._speak_until_ms is not None
                and now_ms > self._speak_until_ms):
            speaking = False
        listening = bool(self._handsfree_on
                         or getattr(self, "_always_listening_on", False))
        if speaking != self._avatar_last_speaking:
            self._avatar_last_speaking = speaking
            self._avatar_panel.set_speaking(speaking)
        if listening != self._avatar_last_listening:
            self._avatar_last_listening = listening
            self._avatar_panel.set_listening(listening)

    def _eye_state(self):
        """The eye's state from the app's own state: speaking
        while a reply is spoken, listening while hands-free is
        on, thinking while a generation is running, else idle.
        Stage 3 S3-7: while the room is live the eye shows
        the room's state — looking (watching the room),
        listening, thinking. "Looking" is not one of the
        eye's drawn states, so it renders as the plain open
        eye — which is what looking looks like."""
        try:
            if self._avatar_last_speaking:
                return "speaking"
            if self._avatar_last_listening:
                return "listening"
            if runnermod.generation_busy():
                return "thinking"
            if getattr(self, "_room_live", False):
                return getattr(self, "_room_eye", "looking")
        except Exception:
            pass
        return "idle"

    def _v15_tick(self):
        """One-minute self-rescheduling tick (V15): fire due
        reminders into chat, and run one thinker tick when
        proactive think-and-speak is on. Guarded throughout —
        a failed tick is quiet, never a crash, and the tick
        always re-arms."""
        try:
            self._fire_due_reminders()
        except Exception:
            pass
        try:
            self._thinker_tick()
        except Exception:
            pass
        try:
            self._look_tick()
        except Exception:
            pass
        try:
            self._screen_tick()
        except Exception:
            pass
        try:
            self._watch_play_tick()
        except Exception:
            pass
        try:
            # Backstop for the waiting line (Bunny's queue,
            # Nov 22): if a drain was ever stranded — a switch
            # flipped mid-chain, a turn that never reached
            # _done — the line still empties within a minute,
            # never stuck silent.
            self._drain_input_queue()
        except Exception:
            pass
        try:
            # Heartbeat (Bunny, Nov 22): leg 6 — about every
            # 10 minutes, at random times, Wren looks at its
            # own lists and checks what it needs to do and
            # whether it is actually doing it, and tells her
            # right away. Same shape as the other legs: its own
            # try/except, its own re-arm is the tick's.
            self._heartbeat_tick()
        except Exception:
            pass
        try:
            self.root.after(60000, self._v15_tick)
        except Exception:
            pass

    def _heartbeat_tick(self):
        """Heartbeat (Bunny, Nov 22): about every 10 minutes,
        at random times, Wren looks at its own lists and checks
        what it needs to do and whether it is actually doing
        it — and tells her right away. Leg 6 on the minute
        tick: the check itself is deterministic (no brain, no
        network, well under a second); the only brain call is
        the occasional reflection, 1 in 4 checks, skipped when
        the brain is busy. Guarded throughout — a failed tick
        is quiet, never a crash. The gate is the one proactive
        gate (think.py::proactive_allowed): Master off
        means nothing happens, including no
        launch catch-up. No new switch. The heartbeat never
        marks anything done itself, and routines are only
        noticed, never started."""
        try:
            from tools import heartbeat as hbmod
        except Exception:
            return
        try:
            sw = switches_info.read_switches()
            ok, _reason = thinkmod.proactive_allowed(sw)
            if not ok:
                return
        except Exception:
            return
        try:
            state = hbmod.load_state()
        except Exception:
            return
        # Parked findings go out first, as soon as Wren is free
        # — her words are always answered before Wren's finding
        # is spoken, and the queue drain runs before this leg.
        try:
            self._heartbeat_deliver_unseen(state)
        except Exception:
            pass
        try:
            now = time.time()
            if not hbmod.is_due(state, now=now):
                return
            if self._heartbeat_busy():
                # Late, not lost: the due time is not redrawn
                # and the check is not skipped — it runs on the
                # next free minute tick.
                return
            findings = hbmod.check(base=BASE)
            reflect = hbmod.reflection_due(state)
            hbmod.advance_after_check(state, now=now)
            hbmod.save_state(state)
            # The telling never waits on the brain: findings go
            # out first, reflection runs after.
            try:
                self._heartbeat_tell(state, findings)
            except Exception:
                pass
            if reflect:
                try:
                    self._heartbeat_reflect(state, sw)
                except Exception:
                    pass
                try:
                    hbmod.save_state(state)
                except Exception:
                    pass
        except Exception:
            pass

    def _heartbeat_busy(self):
        """True while a heartbeat check or telling must wait:
        a generation holds the slot, a reply is being spoken,
        or she is typing in the entry box. Never raises."""
        try:
            if self._queue_busy():
                return True
        except Exception:
            pass
        try:
            return bool((self.chat_entry.get() or "").strip())
        except Exception:
            return False

    def _heartbeat_deliver_unseen(self, state=None):
        """Deliver findings parked unseen, oldest first — the
        same brain-phrased path as a fresh telling (see
        _heartbeat_say): the brain phrases what, if anything,
        to say about each finding, in its own words. Gated on
        proactive_allowed: with the gate off, parked findings
        stay parked, never lost. Only delivers when Wren is
        free; a finding never jumps the line ahead of her
        message. Never raises."""
        try:
            from tools import heartbeat as hbmod
        except Exception:
            return
        try:
            sw = switches_info.read_switches()
            ok, _reason = thinkmod.proactive_allowed(sw)
            if not ok:
                return
        except Exception:
            return
        try:
            if self._heartbeat_busy():
                return
        except Exception:
            pass
        try:
            own_state = state if isinstance(state, dict) \
                else hbmod.load_state()
            parked = hbmod.take_unseen(own_state)
            if not parked:
                return
            items = []
            for finding in parked:
                facts = hbmod.finding_facts(finding)
                if facts:
                    items.append((finding, False, facts))
            if items:
                self._heartbeat_say(own_state, items)
            else:
                hbmod.save_state(own_state)
        except Exception:
            pass

    def _heartbeat_say(self, state, items):
        """Phrase heartbeat findings with the BRAIN, in its own
        words (V40.7): each item is (finding, resurfaced,
        facts). One worker thread phrases them in turn; the
        brain's words reach chat (logged + shown), and each
        finding is marked told — including when the brain
        chooses silence, which is a decision, not a loss (the
        underlying item is re-found by the next check if it
        is still stuck). A failed thread parks the findings
        unseen again, never dropped. Never raises."""
        try:
            from tools import heartbeat as hbmod
        except Exception:
            return
        items = list(items or [])
        if not items:
            return

        def _work():
            out = []
            for finding, resurfaced, facts in items:
                words = chatmod.phrase_in_own_words(
                    "heartbeat", facts)
                out.append((finding, resurfaced, words))
            return out

        def _done(ok, value):
            if not ok:
                for finding, _r, _w in items:
                    try:
                        hbmod.park_unseen(state, [finding])
                    except Exception:
                        pass
                try:
                    hbmod.save_state(state)
                except Exception:
                    pass
                return
            for finding, resurfaced, words in (value or []):
                words = (words or "").strip()
                if words:
                    try:
                        chatmod.log_chat_row("helper", words)
                    except Exception:
                        pass
                    try:
                        self._append_chat("Wren", words)
                    except Exception:
                        pass
                try:
                    hbmod.mark_told(state, finding.get("key"),
                                    resurfaced=resurfaced)
                except Exception:
                    pass
            try:
                hbmod.save_state(state)
            except Exception:
                pass

        self._run_in_thread("Thinking", _work, _done)

    def _heartbeat_tell(self, state, findings):
        """Tell fresh findings right away, in chat — phrased by
        the BRAIN, in its own words (V40.7), never as fixed
        status lines. Told at most once a day; one short
        re-surface the next day, then silence until the item
        changes. A finding that cannot go out because Wren
        got busy mid-delivery is parked unseen, never
        dropped. Never raises."""
        try:
            from tools import heartbeat as hbmod
        except Exception:
            return
        try:
            last_owner_at = None
            try:
                tstate = json.loads(
                    (BASE / "self" / "think_state.json")
                    .read_text(encoding="utf-8"))
                last_owner_at = tstate.get("last_owner_at")
            except Exception:
                last_owner_at = None
            tell, short = hbmod.filter_fresh(
                findings, state, last_owner_at=last_owner_at)
            items = []
            for finding in list(tell):
                if self._heartbeat_busy():
                    hbmod.park_unseen(state, [finding])
                    continue
                facts = hbmod.finding_facts(finding)
                if facts:
                    items.append((finding, False, facts))
            for finding in list(short):
                if self._heartbeat_busy():
                    hbmod.park_unseen(state, [finding])
                    continue
                facts = hbmod.finding_facts(finding)
                if facts:
                    items.append((finding, True,
                                  "Still the case a day later: "
                                  + facts))
            if items:
                self._heartbeat_say(state, items)
            hbmod.save_state(state)
        except Exception:
            pass

    def _heartbeat_reflect(self, state, sw):
        """One reflection round: Wren thinks about a memory on
        its own, has a thought about it, forms an opinion.
        The pick is deterministic (no brain); the thinking
        goes through the thinker route — second model when
        available, main brain otherwise. Skipped, never
        queued, when the brain is busy. Surfacing is Wren's
        call (design §6.4, revised Nov 22 ~23:04): the brain
        says in the same generation whether it wants to
        speak the opinion in chat now ('SAY: ') or just
        think it for now ('THINK: ') — the tray is still
        there for the parked ones, and for a spoken one when
        she is busy. An opinion never enters the user-model
        block. An opinion about Wren itself goes to the
        self-summary instead. Never raises."""
        try:
            from tools import heartbeat as hbmod
        except Exception:
            return
        try:
            if runnermod.generation_busy():
                return
            store = fm.load_memories(
                BASE / "self" / "memories.json")
            rows = [r for r in (store.get("rows") or [])
                    if isinstance(r, dict)
                    and r.get("status") == "live"]
            row = hbmod.pick_reflection_row(
                rows, state.get("reflection_watermark"))
            if row is None:
                return
            thought = {
                "text": ("What do I think about this? %s — form "
                         "an opinion in your own words. If this "
                         "is something you want to tell her right "
                         "now, begin with 'SAY: '. If you'd rather "
                         "just think it for now, begin with "
                         "'THINK: '."
                         % (row.get("text") or "").strip()),
                "topic": (row.get("topic") or "memory"),
                "is_question": True,
                "source": "heartbeat-reflection"}
            decision = thinkmod.decide_reasoning(thought["text"])
            try:
                from tools import thinker_memory as tmem
                memory_context = tmem.read_for_thinker(
                    thought=thought.get("text"), switches=sw)
            except Exception:
                memory_context = {}
            generated = False
            try:
                from tools import two_model as twomod
                st = twomod.status(switches=sw)
                thought, _info = twomod.route_and_generate_thought(
                    thought, st, sw, memory=memory_context,
                    reasoning_task=decision.get("task"))
                generated = bool(_info.get("generated"))
            except Exception:
                generated = False
            opinion = (thought.get("text") or "").strip()
            if not generated or not opinion:
                # No second model, or it gave back nothing
                # usable: the main brain words it, the same
                # shape as the self-review's generation. A
                # brain that gives back nothing usable means
                # no opinion this round — a skipped reflection
                # is not a failure.
                try:
                    prompt = (
                        "You remember this: %s\n"
                        "What do you think about it? Say it in "
                        "your own words, in one or two short "
                        "sentences, as your own opinion. If this "
                        "is something you want to tell her right "
                        "now, begin your answer with 'SAY: '. If "
                        "you'd rather just think it for now, "
                        "begin with 'THINK: '."
                        % (row.get("text") or "").strip())
                    g = brain.generate("chat", prompt,
                                       max_tokens=200)
                    opinion = (g.get("text", "")
                               if isinstance(g, dict) else "").strip()
                except Exception:
                    return
                if not opinion:
                    return
                try:
                    from tools import identity_guard as _idg
                    opinion = _idg.guard_text_best_effort(opinion)
                except Exception:
                    pass
            if not opinion:
                return
            # Wren's call on delivery (§6.4, revised): the
            # prefix is stripped here, so the stored row and
            # the spoken or parked text never carry it.
            opinion, wants_to_speak = hbmod.split_delivery(
                opinion)
            if not opinion:
                return
            # An opinion about Wren itself goes to the
            # self-summary — permission-gated, journaled,
            # owner-visible — not to a reflection row.
            if hbmod.is_self_row(row):
                try:
                    from tools import self_guide as _guide
                    ok, _msg = _guide.update_summary(
                        opinion, source="self", base=BASE)
                except Exception:
                    ok = False
                if ok:
                    state["reflection_watermark"] = {
                        "last_row_id": row.get("id"),
                        "last_at": time.time()}
                    return
                # The door refused: the thought is not lost —
                # it falls through to the normal row + tray.
            saved = hbmod.store_opinion(store, row, opinion)
            if saved is None:
                return
            try:
                fm.save_memories(
                    store, BASE / "self" / "memories.json")
            except Exception:
                return
            state["reflection_watermark"] = {
                "last_row_id": row.get("id"),
                "last_at": time.time()}
            # Wren's call: speak it in chat now when it said
            # so and Wren is free — the same path as a finding
            # line, so it survives a restart. Park it in the
            # tray when it would rather just think it, or when
            # she is busy (the tray release speaks it at a
            # real pause instead).
            if wants_to_speak:
                try:
                    if not self._heartbeat_busy():
                        try:
                            chatmod.log_chat_row("helper", opinion)
                        except Exception:
                            pass
                        try:
                            self._append_chat("Wren", opinion)
                        except Exception:
                            pass
                        return
                except Exception:
                    pass
            try:
                traymod.park({"text": opinion,
                              "topic": (row.get("topic")
                                        or "memory"),
                              "is_question": False,
                              "source": "heartbeat-reflection"})
            except Exception:
                pass
        except Exception:
            pass

    def _heartbeat_catch_up(self):
        """Launch catch-up (Bunny, Nov 22): findings parked
        unseen while the window was closed surface as chat
        lines on next launch, oldest first. It only delivers
        what was already found — it never runs the check at
        launch. Gated on proactive_allowed like every telling.
        Never raises."""
        try:
            self._heartbeat_deliver_unseen()
        except Exception:
            pass

    def _drain_after_turn(self):
        """End of a turn: answer the next waiting message
        first, then — only if no new turn started — deliver
        any parked heartbeat findings, so a finding waits for
        the end of the current turn and never lands in the
        middle of her sentence. Never raises."""
        try:
            self._drain_input_queue()
        except Exception:
            pass
        try:
            if not self._queue_busy():
                self._heartbeat_deliver_unseen()
        except Exception:
            pass

    def _look_tick(self):
        """One look-and-talk tick (audit gap W3): the Looker
        driver the switch never had. The Looker itself decides
        whether a look is due (random 3-15 minutes, quiet
        hours, busy); this tick just drives it. The session
        starts when look-and-talk (or eyes-free) turns on and
        ends when it turns off. The camera switch is the
        hardware gate — with it off, no look starts at all.
        In real-time vision the Looker runs continuously
        instead (Nov 28, V40.2): one held camera, frames
        about twice a second, the room pipeline fed from the
        frames, a describe every ten seconds through the
        seeing loop. Guarded — a failed tick is quiet, never
        a crash."""
        try:
            sw = switches_info.read_switches()
        except Exception:
            return
        wanted = (bool(sw.get("look_and_talk")) or eyes_free_active(sw)) \
            and bool(sw.get("master", True)) \
            and bool(sw.get("camera"))
        if not wanted:
            if getattr(self, "_looker", None) is not None:
                try:
                    self._looker.end_session()
                except Exception:
                    pass
                self._looker = None
            self._looker_failed = False
            self._set_vision_status()
            return
        if getattr(self, "_looker", None) is None:
            if getattr(self, "_looker_failed", False):
                return
            try:
                from tools import looker as lookmod
                looker = lookmod.Looker(
                    describe_fn=self._describe_look,
                    on_look=self._feed_look,
                    on_looking=self._look_looking,
                    is_busy=self._look_busy,
                    on_frame=self._feed_look_still)
                ok, _err = looker.start_session()
                if not ok:
                    self._looker_failed = True
                    self._set_vision_status()
                    return
                self._looker = looker
            except Exception:
                return
        try:
            from tools import switches as switches_mod
            realtime = switches_mod.realtime_active(sw)
        except Exception:
            realtime = False
        if realtime:
            if not self._looker.continuous:
                try:
                    self._looker.start_continuous(
                        on_boxes=self._feed_look_boxes,
                        describe_async_fn=self._describe_look_async)
                except Exception:
                    pass
        else:
            if self._looker.continuous:
                try:
                    self._looker.stop_continuous()
                except Exception:
                    pass
            try:
                self._looker.look_once()
            except Exception:
                pass
        self._set_vision_status()

    def _screen_tick(self):
        """One screen-watch tick (Nov 28, V40.2): the driver
        the GUI never had — nothing ever called attach_screen,
        so the screen was never watched in the GUI even with
        the switch on. The session starts when Screen watch
        (or eyes-free) turns on and ends when it turns off;
        the Master switch stops it. Real-time samples every
        half second, pictures every two — the session is
        re-created when the wanted interval changes, so the
        two modes never share a stale one, and a session
        that died on a capture failure is re-created on the
        next tick. The session's events feed the seeing loop,
        so the narration filter is still the only judge of
        whether one becomes a thought for the brain. Guarded
        — a failed tick is quiet, never a crash."""
        try:
            from tools import switches as switches_mod
            sw = switches_info.read_switches()
        except Exception:
            return
        wanted = (bool(sw.get("screen")) or eyes_free_active(sw)) \
            and bool(sw.get("master", True))
        if not wanted:
            if getattr(self, "_screen_session", None) is not None:
                try:
                    self._screen_session.stop()
                except Exception:
                    pass
                self._screen_session = None
                self._screen_interval = None
            self._screen_failed = False
            self._set_vision_status()
            return
        if getattr(self, "_screen_failed", False):
            return
        try:
            from tools import screen_watch as swmod
            interval = swmod.REALTIME_INTERVAL_SECONDS \
                if switches_mod.realtime_active(sw) \
                else swmod.DEFAULT_INTERVAL_SECONDS
        except Exception:
            interval = 2.0
        session = getattr(self, "_screen_session", None)
        if session is None or not getattr(session, "active", False) \
                or self._screen_interval != interval:
            try:
                if session is not None:
                    session.stop()
            except Exception:
                pass
            try:
                from tools import screen_watch as swmod
                session = swmod.ScreenSession(
                    lambda text: None,
                    describe_fn=self._describe_screen,
                    interval=interval)
                loop = self._get_seeing_loop()
                if loop is None:
                    return
                loop.attach_screen(session)
                ok, _err = session.start()
                if not ok:
                    self._screen_failed = True
                    self._screen_session = None
                    self._screen_interval = None
                    self._set_vision_status()
                    return
                self._screen_session = session
                self._screen_interval = interval
            except Exception:
                self._screen_session = None
                self._screen_interval = None
                return
        self._set_vision_status()

    def _feed_look_still(self, path):
        """A pictures-mode still into the room pipeline
        (Nov 28, V40.2): the Looker's on_frame — the gap the
        room pipeline never had in the GUI. A still fed the
        senses stream but never the room's across-time rules;
        now the still's faces feed entering/looking too.
        Fresh switches every still, so a flip takes effect
        at once. Never raises."""
        try:
            loop = self._get_seeing_loop()
            vision = getattr(loop, "room_vision", None) \
                if loop is not None else None
            if vision is None:
                return
            vision.feed_image(
                path, switches=switches_info.read_switches())
        except Exception:
            pass

    def _feed_look_boxes(self, boxes):
        """Continuous real-time frames into the room pipeline
        (Nov 28, V40.2): the Looker's in-memory face boxes,
        with the latest describe's words for the VLM leg —
        consumed once, on the next frame, so a stale describe
        never re-fires a trigger. Fresh switches every frame.
        Never raises."""
        try:
            loop = self._get_seeing_loop()
            vision = getattr(loop, "room_vision", None) \
                if loop is not None else None
            if vision is None:
                return
            vlm_text = getattr(self, "_latest_look_vlm", None)
            if vlm_text is not None:
                self._latest_look_vlm = None
            vision.feed_frame(
                boxes=list(boxes or []), vlm_text=vlm_text,
                switches=switches_info.read_switches())
            # Mouth motion (Nov 28, V40.2 — voice binding,
            # §11.12): which face's mouth is moving in this
            # frame, so a spoken turn can be filed under the
            # face's bound name. The Looker scored it when
            # the frame was read; the room pipeline maps the
            # boxes to Face labels.
            try:
                looker = getattr(self, "_looker", None)
                moving = looker.mouth_moving_boxes() \
                    if looker is not None else []
                if moving:
                    vision.note_mouth_moving(moving)
            except Exception:
                pass
        except Exception:
            pass

    def _describe_look_async(self, path):
        """One continuous-mode describe through the seeing
        loop (Nov 28, V40.2): describe_async skips when a
        describe is already running, so a busy describe
        means this frame is skipped, never queued, and the
        next interval describes the latest frame. §5 — a
        describe never runs while Wren is speaking or the
        mic is listening (the looker's is_busy rule): a busy
        Wren means this frame is skipped too, and the next
        interval tries again. Returns True when the describe
        started. Never raises."""
        try:
            if self._look_busy():
                return False
            loop = self._get_seeing_loop()
            if loop is None:
                return False
            return bool(loop.describe_async(
                self._describe_look, path,
                on_done=self._look_describe_done))
        except Exception:
            return False

    def _look_describe_done(self, text):
        """A continuous describe finished: its words go to
        the room pipeline's VLM leg once, on the next frame
        (see _feed_look_boxes). Never raises."""
        try:
            if (text or "").strip():
                self._latest_look_vlm = text
        except Exception:
            pass

    def _describe_look(self, path):
        """Describe one camera still for the Looker: built-in
        analysis plus the vision model when its switch is on
        AND a model is actually on disk — asking for a model
        that is not there would put a "Vision model: ..."
        error line in every description, so the VLM half is
        only asked for when it can answer. Switches are read
        fresh on every look, so a flip takes effect without
        restarting the session. Never raises."""
        try:
            sw = switches_info.read_switches()
            use_vlm = bool(sw.get("vision_vlm"))
            if use_vlm:
                try:
                    from tools import room_vision as rvmod
                    use_vlm = bool(rvmod.vlm_model_on_disk())
                except Exception:
                    use_vlm = False
            return visionmod.describe_picture(
                path, use_vlm=use_vlm, switches=sw)
        except Exception:
            return ""

    def _describe_screen(self, _frame_hash=None):
        """Describe what the screen shows right now, for the
        screen watcher: a fresh capture described through
        the vision path, the same engines as a camera look
        (built-in, plus the vision model when its switch is
        on AND a model is actually on disk). The session
        only hands over the changed frame's hash, which
        cannot be described — so this re-captures the screen
        as it is now; on a playing video that is a moment
        later than the change, which is what "what is on
        screen" means. Returns the description, or None
        when the screen cannot be described: the session
        then falls back to "The screen changed." Before this
        method the GUI never passed a describe function at
        all, so every screen change fed that generic line —
        and the repeat filter then silenced every later
        change as the same scene. No screenshot is ever
        kept: one temp file, overwritten and deleted.
        Never raises."""
        path = None
        try:
            from tools import screen_watch as swmod
            tmp = Path(tempfile.gettempdir()) \
                / "wren-screen-describe.png"
            path, _err = swmod.capture_screenshot(path=str(tmp))
            if not path:
                return None
            sw = switches_info.read_switches()
            use_vlm = bool(sw.get("vision_vlm"))
            if use_vlm:
                try:
                    from tools import room_vision as rvmod
                    use_vlm = bool(rvmod.vlm_model_on_disk())
                except Exception:
                    use_vlm = False
            return visionmod.describe_picture(
                path, use_vlm=use_vlm, switches=sw)
        except Exception:
            return None
        finally:
            if path:
                try:
                    Path(path).unlink(missing_ok=True)
                except Exception:
                    pass

    def _feed_look(self, text):
        """A look worth saying feeds the senses stream — the
        thinker decides when it is spoken, like any other
        sense moment. Never straight into chat, never into
        the tray: the look is an input, not a thought yet.
        Never raises."""
        try:
            from tools import senses_stream as streammod
            streammod.record("camera", text, kind="observation")
        except Exception:
            pass

    def _look_looking(self):
        """The 'Looking now' indicator while a look is in
        progress. Never raises."""
        try:
            self._set_status("Looking now…")
        except Exception:
            pass

    def _look_busy(self):
        """Busy for the Looker: a reply being spoken, the mic
        listening, or the room answering. Never raises."""
        try:
            if getattr(self, "_room_answering", False):
                return True
            if getattr(self, "_avatar_last_speaking", False):
                return True
            if getattr(self, "_avatar_last_listening", False):
                return True
        except Exception:
            pass
        return False

    def _watch_play_tick(self):
        """One watch-you-play tick (audit gap W6): the
        GameWatcher driver the switch never had. The watcher
        itself cheers only at good moments, once per session.
        Gated on watch_play + screen (or eyes-free) + master;
        The Master switch stops it. Guarded — a failed tick is
        quiet, never a crash."""
        try:
            sw = switches_info.read_switches()
        except Exception:
            return
        wanted = bool(sw.get("watch_play")) \
            and (bool(sw.get("screen")) or eyes_free_active(sw)) \
            and bool(sw.get("master", True))
        if not wanted:
            if getattr(self, "_watcher", None) is not None:
                try:
                    self._watcher.stop()
                except Exception:
                    pass
                self._watcher = None
            return
        if getattr(self, "_watcher", None) is None:
            try:
                from tools import watch_play as wpmod
                watcher = wpmod.GameWatcher(
                    capture_fn=self._watch_capture,
                    on_cheer=self._feed_cheer)
                watcher.start()
                self._watcher = watcher
            except Exception:
                return
        try:
            self._watcher.check()
        except Exception:
            pass

    def _watch_capture(self):
        """One screen OCR read for the GameWatcher: capture the
        screen to a temp file, read its text, delete the file.
        No screenshot is ever kept. The OCR text also feeds
        the senses stream (source "screen"), so the thinker
        sees the screen the same way it sees the camera and
        the audio — the watcher decides the cheer, the
        thinker decides what is spoken. Never raises — a
        failed capture reads as empty text, never a cheer."""
        path = None
        try:
            from tools import screen_watch as swmod
            from tools import vision as visionmod
            tmp = Path(tempfile.gettempdir()) / "wren-watch-play.png"
            path, _err = swmod.capture_screenshot(path=str(tmp))
            if not path:
                return ""
            text = visionmod.ocr_text(path)
            if (text or "").strip():
                try:
                    from tools import senses_stream as streammod
                    streammod.record("screen", text,
                                     kind="screen_ocr")
                except Exception:
                    pass
            return text
        except Exception:
            return ""
        finally:
            if path:
                try:
                    Path(path).unlink(missing_ok=True)
                except Exception:
                    pass

    def _feed_cheer(self, text):
        """A cheer feeds the senses stream — the thinker
        decides when it is spoken, like any other sense
        moment. Never straight into chat, never into the
        tray: the cheer is an input, not a thought yet.
        Never raises."""
        try:
            from tools import senses_stream as streammod
            streammod.record("screen", text, kind="cheer")
        except Exception:
            pass

    def _fire_due_reminders(self):
        """Exact-time reminders (#28): a 6pm reminder fires at
        6pm, not only on the next reply after 6pm. Due reminders
        land in chat, where she sees them when she looks.
        Missed check-in (Nov 15): a reminder whose day passed
        while Wren was closed gets asked about once — "I was
        closed when it came due, did you make it?" — one
        question at a time, never twice. Runs on the
        60-second tick from launch, so within a minute of
        opening, like the due firing itself."""
        try:
            sw = switches_info.read_switches()
            if not sw.get("reminders", True):
                return
            res = trackermod.reminders()
            if isinstance(res, dict):
                items = res.get("items") or []
            else:
                items = res or []
        except Exception:
            return
        # NOTE (Nov 15): reminders() returns a dict — the
        # old code passed the whole dict to due_now(), which
        # iterates dict keys, so nothing ever fired. The
        # list is unwrapped here AND in due_now itself.
        # Event-anchored reminders (V40.10, Gate 4) resolve
        # their event fresh from the local calendar, so the
        # base is passed for the re-read.
        try:
            due = remindmod.due_now(items, base=BASE)
        except Exception:
            due = []
        for item in due:
            line = remindmod.fire_line(item)
            try:
                chatmod.log_chat_row("helper", line)
            except Exception:
                pass
            try:
                self._append_chat("Wren", line)
            except Exception:
                pass
        if due:
            try:
                remindmod.mark_fired(due)
            except Exception:
                pass
        # Missed check-in: one question per tick, earliest
        # first, only when no question is outstanding.
        try:
            from tools import dialogue_state as _ds
            if _ds.pending() is not None:
                return
            missed = remindmod.missed_now(items)
            if not missed:
                return
            item = missed[0]
            line = remindmod.checkin_line(item)
            try:
                chatmod.log_chat_row("helper", line)
            except Exception:
                pass
            try:
                self._append_chat("Wren", line)
            except Exception:
                pass
            try:
                remindmod.mark_asked([item])
            except Exception:
                pass
            try:
                _ds.set_pending(
                    "missed_checkin", line,
                    remindmod.checkin_canonical(item))
            except Exception:
                pass
        except Exception:
            pass

    def _maybe_start_daemon(self):
        """The daemon starts with the program (Stage 4 S8,
        Bunny Nov 12 ~02:55) — when the three gates hold
        (background_jobs + unattended ON, master on, nothing
        revoked). Called at launch and
        whenever a gate switch flips: if the gates just
        failed, a running daemon stops; if they just opened,
        it starts. Never raises, never pops up."""
        try:
            from tools import daemon as daemonmod
            if self._daemon is None:
                self._daemon = daemonmod.Daemon(
                    switches=switches_info.read_switches())
            else:
                self._daemon.switches = switches_info.read_switches()
            if self._daemon.running:
                ok, _reason = self._daemon._gates()
                if not ok:
                    self._daemon.stop()
            else:
                self._daemon.start()
        except Exception:
            pass

    def _maybe_start_remote(self):
        """The remote endpoint (Stage 5 S5) starts with the
        program when the gates hold (remote_access + master +
        automation ON, a token and a tailnet
        address configured) — and stops when they fail. A
        hand-stop (remote stop, or the phone's Stop control)
        stays stopped: the flag below is set when a stop was
        requested, and only a program restart or an explicit
        remote start clears it. A gate failure is different —
        when the master switch comes back on, the endpoint
        starts again, like the daemon. Never raises, never
        pops up."""
        try:
            from tools import remote as remotemod
            if self._remote_endpoint is None:
                self._remote_endpoint = remotemod.RemoteEndpoint(
                    switches=switches_info.read_switches)
            else:
                self._remote_endpoint._switches = \
                    switches_info.read_switches
            if self._remote_endpoint.listening():
                if remotemod.stop_requested():
                    self._remote_hand_stopped = True
                self._remote_endpoint.ensure_listener()
                return
            if self._remote_hand_stopped:
                return
            self._remote_endpoint.start()
        except Exception:
            pass

    def _get_seeing_loop(self):
        """The app's seeing loop (Stage 4 S4), created on
        first use. One loop for the app — the thinker tick
        and the room tick both drain from it, so a sight
        speaks once, through whichever mouth is live."""
        try:
            if self._seeing_loop is None:
                from tools import seeing_loop as seemod
                self._seeing_loop = seemod.SeeingLoop(
                    switches=switches_info.read_switches())
                # Stage 5 S6: the camera-aware room pipeline
                # rides the seeing loop — its triggers feed
                # the loop like any other sight, so the
                # decider's narration filter is still the
                # only judge of whether one becomes a thought
                # for the brain. The
                # pipeline needs the camera switch ON and a
                # camera; without them it refuses plainly
                # and fires nothing.
                try:
                    from tools import room_vision as rvmod
                    vision = rvmod.RoomVision(
                        switches=switches_info.read_switches())
                    self._seeing_loop.attach_room_vision(vision)
                except Exception:
                    pass
            # The room pipeline's switches are refreshed on
            # every use (Nov 28, V40.2): the pipeline was
            # built with the switches at creation time, and a
            # flip after that must take effect at once — the
            # camera/people-tracker gates read them on every
            # frame, and faces_now/display_faces_now read them
            # too. Cheap (one file read) and idempotent.
            try:
                vision = getattr(self._seeing_loop,
                                 "room_vision", None)
                if vision is not None:
                    vision.switches = dict(
                        switches_info.read_switches())
            except Exception:
                pass
            return self._seeing_loop
        except Exception:
            return None

    def _thinker_tick(self):
        """One proactive think tick (#3, reworked Nov 13): pick
        a genuine thought and park it in the tray, then try to
        release it into chat at a real pause. Never interrupts
        chat — the release only happens into a pause. Master off
        (or think-and-speak off) means no thought at all. The
        picker reads the senses stream
        (camera, screen, audio — all three feed it), the
        notebook's due wonders, chained curiosities, research,
        due follow-ups, memories, and letters waiting, in
        that order. Follow-ups and open interests are the
        lowest-priority candidates — they only speak when
        nothing higher is waiting."""
        try:
            sw = switches_info.read_switches()
            ok, _reason = thinkmod.proactive_allowed(sw)
            if not ok:
                return
            busy = bool(runnermod.generation_busy())
            state = {}
            try:
                state = json.loads(
                    (BASE / "self" / "think_state.json").read_text())
            except (OSError, ValueError):
                state = {}
            thinker = thinkmod.Thinker(state)
            # Health watch (Nov 14 sweep fix): Wren checking
            # itself and the machine, wired into the think tick
            # so a finding speaks at a real pause — only when
            # something is actually wrong, never nagging. The
            # helper is the same shape as main.py's.
            # Self-access (V27): the findings are cached for
            # this tick — the thinker and the self-access door
            # read the same list, and check_all() is never
            # called twice in a tick (a second call would mark
            # the findings spoken and silence them).
            _health_cache = {}

            def _health_findings():
                if "findings" not in _health_cache:
                    try:
                        from tools import health_watch as hwmod
                        _health_cache["findings"] = hwmod.check_all()
                    except Exception:
                        _health_cache["findings"] = []
                # Calendar (V40.10, Gate 4): a conflict is a
                # finding ("two things at 3pm"), and a stale
                # copy with events in it is a finding too. A
                # plain next event is NOT a finding — it is a
                # thought for the picker, not an alarm. The
                # health watch's own daily dedupe tells each
                # finding at most once a day.
                try:
                    from tools import calendar as _calmod
                    _cal_findings = _calmod.calendar_findings(
                        base=BASE)
                    if _cal_findings:
                        _health_cache["findings"] = \
                            list(_health_cache["findings"]) \
                            + list(_cal_findings)
                except Exception:
                    pass
                return list(_health_cache["findings"])

            # Self-review (V28, item 9): on a quiet tick the
            # thinker runs the next bounded review section —
            # recent first, watermarked, never the whole
            # history. The brain's judgment is one generation
            # on the section; without a brain the pass only
            # applies deterministic updates and moves the
            # watermark. Never raises.
            def _self_review():
                try:
                    from tools import self_guide as _guidemod
                    store = fm.load_memories(
                        BASE / "self" / "memories.json")

                    def _gen(prompt):
                        try:
                            g = brain.generate("chat", prompt,
                                               max_tokens=200)
                            return g.get("text", "") \
                                if isinstance(g, dict) else ""
                        except Exception:
                            return ""

                    return _guidemod.review_next_section(
                        store, base=BASE, generate_fn=_gen)
                except Exception:
                    return None
            try:
                cur = curiosity.load_curiosities()
            except Exception:
                cur = []
            try:
                rows = fm.live_rows(fm.load_memories())
            except Exception:
                rows = []
            try:
                from tools import followups as fumod

                fus = fumod.due_followups()
            except Exception:
                fus = []
            try:
                from tools import interests as intmod

                ints = intmod.open_interests()
            except Exception:
                ints = []
            # Stage 4 S4: vision observations from the seeing
            # loop arrive at the thinker as text lines — the
            # thinker judges them first (they are live) through
            # the narration filter, and only the filter can let
            # one become a thought. Draining here is what stops
            # a sight being thought about twice (the room tick
            # drains the same queue when the room is live).
            observations = []
            try:
                loop = self._get_seeing_loop()
                if loop is not None:
                    observations = loop.drain_observations()
            except Exception:
                observations = []
            # The senses stream: new lines since the last tick,
            # from all three senses. The thinker scores them
            # and decides per line whether to speak, stay quiet,
            # or remember for later.
            stream_lines = []
            try:
                from tools import senses_stream as streammod

                stream_lines = streammod.lines(
                    since=thinker.last_stream_at)
            except Exception:
                stream_lines = []
            # Sight memory (V40.7 Slice 3): sights drained
            # here never reach a decider tick, so they are
            # persisted now — a sight Wren does not speak
            # about is still remembered. Same as the CLI
            # think tick (main.py _think_tick).
            try:
                _sight_store = fm.load_memories()
                if fm.store_stream_sights(_sight_store,
                                          stream_lines):
                    fm.save_memories(_sight_store)
            except Exception:
                pass
            # People names, for the relevance test: a line that
            # names someone Wren knows is worth more.
            people_names = []
            try:
                book = fm.load_people()
                people_names = [p.get("name") for p in
                                fm.list_people(book)
                                if p.get("name")]
            except Exception:
                people_names = []
            # Letters waiting, for the picker's last step.
            letters_waiting = []
            try:
                from tools import letters_voice as lvmod

                letters_waiting = [
                    (w.get("name") or "").strip()
                    for w in lvmod.waiting_letters()
                    if (w.get("name") or "").strip()]
            except Exception:
                letters_waiting = []
            # Forgot-to-tell (V40.10, Gate 2 — speak up):
            # things Wren meant to tell the owner but has not
            # yet — a message for the owner it never passed on,
            # or a message it decided not to deliver. Oldest
            # first, one per release; the picker's repeat guard
            # skips one already spoken. The owner names come
            # from the people book, the same as the picker
            # above.
            forgot_to_tell = []
            try:
                from tools import message_delivery as _mdmod
                _owner_names = []
                try:
                    import tools.speakers as speakermod
                    _owner_names = speakermod.owner_names(
                        fm.load_people())
                except Exception:
                    _owner_names = []
                forgot_to_tell = _mdmod.forgot_to_tell_candidates(
                    base=BASE, owner_names=_owner_names)
            except Exception:
                forgot_to_tell = []
            # Calendar (V40.10, Gate 4): the next event within
            # the hour, as a picker candidate — a thought, not
            # an alarm. A conflict never reaches the picker; it
            # is a health-watch finding instead (see
            # _health_findings above).
            calendar_candidates = []
            try:
                from tools import calendar as _calmod
                calendar_candidates = \
                    _calmod.calendar_pick_candidates(base=BASE)
            except Exception:
                calendar_candidates = []
            # Availability hold (V40.10, Gate 4): while an
            # event is on, Wren holds non-urgent unprompted
            # speech and solo acts until it ends — then brings
            # them up. It NEVER blocks urgent/health items or
            # owner-initiated talk: only the picker and the
            # self-access tick actions are held, never the
            # health watch, wonders, live observations, or the
            # senses stream. The hold is announced once per
            # event, not nagged — the announced event's uid is
            # kept in self/calendar_hold.json, and a new event
            # announces again.
            hold_picker = False
            hold_announce = ""
            try:
                from tools import calendar as _calmod
                _now_event = _calmod.event_now(base=BASE)
                _hold_path = BASE / "self" / "calendar_hold.json"
                _hold_uid = ""
                try:
                    _hold_uid = json.loads(
                        _hold_path.read_text(
                            encoding="utf-8")).get("uid") or ""
                except Exception:
                    _hold_uid = ""
                if _now_event is not None:
                    hold_picker = True
                    _uid = str(_now_event.get("uid") or
                               _now_event.get("summary") or "")
                    if _uid and _uid != _hold_uid:
                        _when = _calmod._when_text(_now_event)
                        hold_announce = (
                            "You have %s%s — I will hold the "
                            "small stuff till after."
                            % ((_now_event.get("summary")
                               or "something on").strip(),
                               (" at " + _when) if _when else ""))
                        try:
                            _hold_path.write_text(
                                json.dumps({"uid": _uid},
                                           indent=2),
                                encoding="utf-8")
                        except OSError:
                            pass
                elif _hold_uid:
                    try:
                        _hold_path.unlink()
                    except OSError:
                        pass
            except Exception:
                hold_picker = False
                hold_announce = ""
            thought = thinker.tick(
                curiosities=cur, memory_rows=rows,
                busy=busy, followups=fus, interests=ints,
                observations=observations, switches=sw,
                people_names=people_names,
                stream_lines=stream_lines,
                letters_waiting=letters_waiting,
                forgot_to_tell=forgot_to_tell,
                calendar=calendar_candidates,
                hold_picker=hold_picker,
                proactive_path=BASE / "self" / "proactive_state.json",
                health_fn=_health_findings,
                research_fn=lambda: thinkmod.research_thought(sw),
                self_review_fn=_self_review)
            try:
                (BASE / "self" / "think_state.json").write_text(
                    json.dumps(thinker.to_state(), indent=2))
            except OSError:
                pass
            # Self-access (V27): at most one self-change per
            # tick — repair, letter, backup, or a trust proposal
            # — announced in plain words through the tray, like
            # any other thought. The announcement parks only
            # when the tray is empty, so it never eats the
            # thinker's own thought; a pending announcement
            # retries next tick. The repair half only runs when
            # the thinker reached the health step this tick
            # (findings cached) — when it did not, the repair
            # waits for a tick where it did. The availability
            # hold (V40.10, Gate 4) skips solo acts while an
            # event is on — they wait until the event ends.
            # Never raises.
            if hold_announce and thought is None and \
                    not traymod.has_thought():
                traymod.park({"text": hold_announce,
                              "topic": hold_announce[:40],
                              "is_question": False,
                              "source": "calendar hold",
                              "kind": "calendar-hold"})
            if not hold_picker:
                try:
                    from tools import self_access as _samod
                    _sa_line, _sa_rec = _samod.think_tick_actions(
                        sw, BASE,
                        health_findings=_health_cache.get("findings"))
                    if _sa_line and _sa_rec is not None and \
                            thought is None and \
                            not traymod.has_thought():
                        traymod.park({"text": _sa_line,
                                      "topic": _sa_line[:40],
                                      "is_question": False,
                                      "source": "self-access",
                                      "kind": "self-change"})
                        _samod.mark_announced(_sa_rec.get("id"), BASE)
                except Exception:
                    pass
            if thought is not None:
                # Stage 3 S3-6: the same wiring as the CLI think
                # tick — the thinker reads its own memory, then
                # the thought is routed to the second model when
                # the mode is "together" and parallel respond is
                # on. Delivery is unchanged: the tray, never chat.
                try:
                    from tools import thinker_memory as tmem

                    memory_context = tmem.read_for_thinker(
                        thought=thought.get("text"), switches=sw)
                except Exception:
                    memory_context = {}
                try:
                    from tools import two_model as twomod

                    st = twomod.status(switches=sw)
                    thought, _tinfo = twomod.route_and_generate_thought(
                        thought, st, sw, memory=memory_context)
                except Exception:
                    pass
                if thought.get("interest_id") is not None:
                    try:
                        from tools import interests as intmod

                        intmod.mark_asked(thought["interest_id"])
                    except Exception:
                        pass
                if thought.get("wonder_id") is not None:
                    # The wonder has left the notebook and is
                    # now in the tray — mark it spoken so it is
                    # not raised again. The tray keeps the
                    # thought itself, so nothing is lost if the
                    # release waits for a pause.
                    try:
                        from tools import thinker_notebook as nbmod

                        nbmod.mark_spoken(thought["wonder_id"])
                    except Exception:
                        pass
                traymod.park(thought)
            # Whether or not a new thought was picked, a parked
            # thought whose pause has come releases now.
            try:
                self._release_parked_thought()
            except Exception:
                pass
        except Exception:
            pass

    def _release_parked_thought(self):
        """Release the parked thought into chat at a real pause
        (Bunny, Nov 13 ~21:44 — thoughts go straight into
        chat, never behind a button). The release is the
        delivery: it happens only when the owner has not typed
        or talked for about 10 minutes, nothing is busy, the
        owner has not asked for quiet, and the response window
        allows it (she answered the last unprompted thought,
        or something new has happened since). One thought per
        pause: releasing notes the unprompted speak, so a
        second release waits for new owner activity or a new
        scored event. Never raises."""
        try:
            if not traymod.has_thought():
                return
        except Exception:
            return
        try:
            sw = switches_info.read_switches()
            ok, _reason = thinkmod.proactive_allowed(sw)
            if not ok:
                return
            from tools import proactive_state as pstate
            state = pstate.load_state()
            last_owner = state.get("last_owner_activity_at")
            typing = False
            try:
                typing = bool((self.chat_entry.get() or "").strip())
            except Exception:
                typing = False
            busy = (bool(runnermod.generation_busy())
                    or self._look_busy() or typing)
            pause, _why = thinkmod.is_real_pause(
                last_owner, busy=busy)
            if not pause:
                return
            if pstate.is_quiet():
                return
            ok, _why = thinkmod.should_speak(
                last_owner_at=last_owner, busy=busy, snoozed=False,
                last_unprompted_at=state.get("last_unprompted_at"),
                last_scored_event_at=state.get("last_scored_event_at"))
            if not ok:
                return
            thought = traymod.release()
            if thought is None:
                return
            # Context thoughts (V40.7): a sight, a curiosity, a
            # health finding — the text is CONTEXT for the
            # brain, never words to read out. The brain phrases
            # it in its own words, or says nothing. Wren's own
            # saved thoughts (notebook wonders and the like)
            # carry no needs_brain flag and are read out
            # exactly as saved, as before.
            if thought.get("needs_brain"):
                self._release_brain_thought(thought, sw)
                return
            text = (thought.get("text") or "").strip()
            if not text:
                return
            try:
                chatmod.log_chat_row("helper", text)
            except Exception:
                pass
            self._append_chat("Wren", text)
            try:
                pstate.note_unprompted_spoken()
            except Exception:
                pass
            # Action ledger (V40.10): Wren spoke a thought on
            # its own — one record, so the already-did-it door
            # and the self-review can see what Wren said
            # unprompted. Source "own": nobody asked for it.
            try:
                from tools import action_ledger as _ledgermod
                _ledgermod.record(
                    action="spoke a thought", canonical=text,
                    said=text, did="spoke (own thought)",
                    for_whom="owner", context="thinker release",
                    source="own", outcome="ok")
            except Exception:
                pass
            # Self-expression (V26): a vivid wonder may carry
            # a picture — drawn off the main thread, so a slow
            # picture never blocks the window; the words are
            # already out, the picture joins them when ready.
            # Words only when the gate says no (an abstract
            # wonder, a switch off) — silent,
            # never an announcement. A tune (V40.10, Gate 5)
            # may join it the same way: a thought with a
            # feeling strong enough to carry a tune, made off
            # the main thread, the file named in chat when
            # ready. Instrumental only — never a song with
            # words.
            try:
                from tools import thought_picture as _tp
                _wonder = {"source": thought.get("source"),
                           "text": text,
                           "topic": thought.get("topic"),
                           "thought_id": thought.get("thought_id")}
                _sw2 = dict(sw)

                def _draw_wonder():
                    return _tp.maybe_draw_for_release(
                        _wonder, switches=_sw2)

                def _show_wonder(ok, value):
                    # The picture joins the words when ready —
                    # no canned disclaimer line about it (V40.7:
                    # the line is dropped; the picture speaks
                    # for itself, or the brain mentions it).
                    try:
                        if ok and isinstance(value, dict) \
                                and value.get("path"):
                            self._append_chat_image(value["path"])
                    except Exception:
                        pass

                self._run_in_thread("Drawing", _draw_wonder,
                                    _show_wonder)
            except Exception:
                pass
            try:
                from tools import thought_tune as _tt
                _tune_thought = {"source": thought.get("source"),
                                 "text": text,
                                 "topic": thought.get("topic"),
                                 "feeling": thought.get("feeling"),
                                 "thought_id": thought.get(
                                     "thought_id")}
                _sw3 = dict(sw)

                def _make_tune():
                    return _tt.maybe_tune_for_release(
                        _tune_thought, switches=_sw3)

                def _show_tune(ok, value):
                    # The tune joins the words when ready — the
                    # file is named in chat, like a picture.
                    # Never auto-played: if a voice session is
                    # live, Wren offers to play it aloud.
                    try:
                        if ok and isinstance(value, dict) \
                                and value.get("path"):
                            self._append_chat(
                                "Wren", _tt.tune_line(
                                    text, value["path"]))
                    except Exception:
                        pass

                self._run_in_thread("Tuning", _make_tune,
                                    _show_tune)
            except Exception:
                pass
        except Exception:
            pass

    def _release_brain_thought(self, thought, sw):
        """Release a context thought (V40.7): the parked text
        is FACTS for the brain — a sight description, a
        curiosity topic, a health finding — never words to
        read out. The brain phrases anything said about it
        in its own words, off the main thread; only the
        brain's words reach chat, and only when the brain
        actually says something. A silence notes nothing as
        spoken, so the next pause can try again (the sight
        is already in memory; the curiosity stays open).
        Never raises."""
        try:
            thought = thought or {}
            source = (thought.get("source") or "").strip()
            text = (thought.get("text") or "").strip()
            facts = thought.get("facts")
            if source == "curiosity":
                kind = "curiosity"
                topic = (thought.get("topic") or "").strip()
                spark = (thought.get("spark") or "").strip()
                facts_text = topic
                if spark and spark.lower() not in topic.lower():
                    facts_text = "%s — %s" % (topic, spark)
            elif source == "health watch":
                kind = "heartbeat"
                if isinstance(facts, list):
                    facts_text = " ".join(
                        str(f).strip() for f in facts if str(f).strip())
                elif isinstance(facts, dict):
                    facts_text = " ".join(
                        "%s: %s" % (k, v)
                        for k, v in facts.items())
                else:
                    facts_text = text
            else:
                kind = "sight"
                if isinstance(facts, dict):
                    bits = []
                    if facts.get("display"):
                        bits.append(str(facts["display"]))
                    if facts.get("event"):
                        bits.append(str(facts["event"]))
                    if facts.get("needs_name"):
                        bits.append("you do not know who this is yet")
                    facts_text = " ".join(bits) or text
                    if facts.get("needs_name"):
                        facts_text += (" — ask who they are, in "
                                       "your own words.")
                elif isinstance(facts, str) and facts.strip():
                    facts_text = facts.strip()
                else:
                    facts_text = text
            if not facts_text:
                return

            def _work():
                return chatmod.phrase_in_own_words(kind, facts_text)

            def _done(ok, value):
                if not ok:
                    return
                words = (value or "").strip()
                if not words:
                    return
                try:
                    chatmod.log_chat_row("helper", words)
                except Exception:
                    pass
                try:
                    self._append_chat("Wren", words)
                except Exception:
                    pass
                try:
                    from tools import proactive_state as pstate
                    pstate.note_unprompted_spoken()
                except Exception:
                    pass
                # Action ledger (V40.10): Wren spoke a thought
                # on its own, phrased by the brain — one
                # record, source "own", like the verbatim
                # release above.
                try:
                    from tools import action_ledger as _ledgermod
                    _ledgermod.record(
                        action="spoke a thought", canonical=words,
                        said=words, did="spoke (brain-phrased thought)",
                        for_whom="owner", context="thinker release",
                        source="own", outcome="ok")
                except Exception:
                    pass
                # Self-expression (V26): a vivid wonder may
                # carry a picture — drawn from the brain's
                # words, like the verbatim path above. A tune
                # (V40.10, Gate 5) may join it the same way:
                # a thought with a feeling strong enough to
                # carry a tune, made off the main thread, the
                # file named in chat when ready. Instrumental
                # only — never a song with words.
                try:
                    from tools import thought_picture as _tp
                    _wonder = {"source": source,
                               "text": words,
                               "topic": thought.get("topic"),
                               "thought_id": thought.get("thought_id")}
                    _sw2 = dict(sw or {})

                    def _draw_wonder():
                        return _tp.maybe_draw_for_release(
                            _wonder, switches=_sw2)

                    def _show_wonder(ok2, value2):
                        try:
                            if ok2 and isinstance(value2, dict) \
                                    and value2.get("path"):
                                self._append_chat_image(value2["path"])
                        except Exception:
                            pass

                    self._run_in_thread("Drawing", _draw_wonder,
                                        _show_wonder)
                except Exception:
                    pass
                try:
                    from tools import thought_tune as _tt
                    _tune_thought = {"source": source,
                                     "text": words,
                                     "topic": thought.get("topic"),
                                     "feeling": thought.get(
                                         "feeling"),
                                     "thought_id": thought.get(
                                         "thought_id")}
                    _sw3 = dict(sw or {})

                    def _make_tune():
                        return _tt.maybe_tune_for_release(
                            _tune_thought, switches=_sw3)

                    def _show_tune(ok, value):
                        try:
                            if ok and isinstance(value, dict) \
                                    and value.get("path"):
                                self._append_chat(
                                    "Wren", _tt.tune_line(
                                        words, value["path"]))
                        except Exception:
                            pass

                    self._run_in_thread("Tuning", _make_tune,
                                        _show_tune)
                except Exception:
                    pass

            self._run_in_thread("Thinking", _work, _done)
        except Exception:
            pass

    def _room_tick_ms(self):
        """How often the room tick runs: every second in
        real-time vision (Nov 28, V40.2 — Q4: as fast as
        possible, instant on powerful computers), every five
        seconds in pictures mode, as before. The quiet-room
        early return keeps the 1-second tick cheap — a quiet
        room costs one decider pass that returns at once.
        Never raises."""
        try:
            from tools import switches as switches_mod
            if switches_mod.realtime_active(
                    switches_info.read_switches()):
                return 1000
        except Exception:
            pass
        return 5000

    def _room_tick(self):
        """One live-room tick (Stage 3 S3-7): every 5 seconds
        while the room is live, run one decider tick, so the
        decider's picks actually happen in a room rather
        than on demand. Self-rescheduling, guarded
        throughout — a failed tick is quiet, never a crash,
        and the tick always re-arms.

        The tick only picks: a picked room message is
        answered through the normal chat turn
        (``_room_answer``), never with invented words. A
        "not important now" pick is answered by the BRAIN,
        in its own words (``_room_ask_what_matters``) — no
        canned line anywhere on that path. A picked sight
        becomes a THOUGHT (``_room_think_sight``): it parks
        in the thought tray, and the tray releases it into
        chat only at a genuine pause (tools/think.py
        is_real_pause) — the room never speaks unprompted
        over someone (V40.7). While a room answer is
        generating, the tick waits (the decider's busy rule),
        so nothing is picked twice and nothing is dropped."""
        try:
            self.root.after(self._room_tick_ms(), self._room_tick)
        except Exception:
            pass
        # Stage 5 S5: the remote endpoint is re-checked every
        # tick — a failed gate or a stop request kills the
        # listener, never re-starts it — and someone sitting
        # at the PC can always see a remote session: the
        # status line says so while one is active, and goes
        # back to Ready when it ends. Guarded throughout —
        # the indicator can never break the tick.
        try:
            self._maybe_start_remote()
        except Exception:
            pass
        try:
            from tools import remote as remotemod
            active = remotemod.session_status().get("active", False)
            if active and not self._remote_session_shown:
                self._set_status(remotemod.session_line())
                self._remote_session_shown = True
            elif not active and self._remote_session_shown:
                self._set_status("Ready.")
                self._remote_session_shown = False
        except Exception:
            pass
        try:
            import tools.board as boardmod
            try:
                pending = livemod.pending_count()
            except Exception:
                pending = 0
            self._room_live = bool(pending)
            # Stage 4 S4: sights from the seeing loop are also
            # a reason to run the tick — a quiet room with a
            # fresh sight still gets a decider pass, so the
            # sight can become a thought when nothing else is
            # waiting.
            loop = None
            try:
                loop = self._get_seeing_loop()
            except Exception:
                loop = None
            queued_sights = loop.queued() if loop is not None else []
            if not pending and not queued_sights:
                self._room_eye = "looking"
                try:
                    self._room_eye_label.configure(
                        text="Eye: looking — the room is quiet, "
                             "nothing waiting.")
                except Exception:
                    pass
                return
            sw = switches_info.read_switches()
            busy = bool(runnermod.generation_busy()) or bool(
                getattr(self, "_room_answering", False))
            listening = bool(getattr(self, "_avatar_last_listening",
                                     False))
            # While a describe runs the seer is working, so the
            # eye shows thinking — the room eye is one
            # indicator, three states (decision 48).
            thinking = bool(runnermod.generation_busy()) or bool(
                loop.describe_busy() if loop is not None else False)
            # Sights are drained by sight_candidates() — so
            # they are only handed over when this tick can
            # actually judge them. A busy tick (or Master off)
            # returns "wait" without looking at its
            # candidates, so handing sights over then would
            # drop them unjudged — the "waits for the next
            # tick" promise would be a lie. Withheld sights
            # stay queued and are judged on the next tick that
            # can take them; sights older than the loop's age
            # bound are dropped as stale instead.
            can_judge_sights = bool(sw.get("master", True)) \
                and not busy
            decision = boardmod.room_tick_once(
                switches=sw, busy=busy, listening=listening,
                thinking=thinking,
                extra_candidates=(loop.sight_candidates(
                    now=time.time())
                    if loop is not None and can_judge_sights
                    else None))
            self._room_eye = decision.get("eye") or "looking"
            eye_text = {
                "looking": "Eye: looking — watching the room.",
                "listening": "Eye: listening — hearing the room.",
                "thinking": "Eye: thinking — working out a reply.",
            }.get(self._room_eye,
                  "Eye: looking — watching the room.")
            try:
                self._room_eye_label.configure(text=eye_text)
            except Exception:
                pass
            action = decision.get("action")
            if action == "ask_what_matters":
                self._room_ask_what_matters(decision)
                self._refresh_live()
            elif action == "answer" and not busy:
                self._room_answer(decision)
            elif action == "think_sight" and not busy:
                self._room_think_sight(decision)
            self._refresh_live()
        except Exception:
            pass

    def _room_think_sight(self, decision):
        """Park one picked sight as a thought (V40.7): the
        decider picked it through the narration filter, so it
        is worth thinking about — but a sight never speaks by
        itself. It parks in the thought tray as CONTEXT for
        the brain (``needs_brain``), and the tray releases it
        into chat only at a genuine pause, where the brain
        phrases anything said about it in its own words, or
        says nothing. The sight's own text is never read out
        verbatim. Never raises."""
        try:
            cand = (decision or {}).get("candidate") or {}
            text = (cand.get("text") or "").strip()
            if not text:
                return
            facts = cand.get("facts")
            if facts is None:
                facts = text
            try:
                traymod.park({
                    "text": text,
                    "topic": cand.get("topic") or "",
                    "is_question": False,
                    "source": "seeing",
                    "kind": "sight",
                    "needs_brain": True,
                    "facts": facts})
            except Exception:
                pass
            # The tray releases at the next real pause; try
            # now, in case the pause is already here.
            try:
                self._release_parked_thought()
            except Exception:
                pass
        except Exception:
            pass

    def _room_ask_what_matters(self, decision):
        """Answer a "not important now" pick with the BRAIN's
        own words (V40.7): what IS important now, or whether
        they want to talk about or do something else instead.
        No canned line anywhere on this path. The brain
        phrases the ask off the main thread; the message is
        marked handled with the brain's words — or, when the
        brain says nothing, with an empty reply, so the same
        message is not re-picked and re-asked forever. A
        failed generation marks nothing handled, so the
        message stays queued for the next tick. While the
        brain phrases, the room counts as answering, so the
        tick does not pick the same message twice. Never
        raises."""
        try:
            cand = (decision or {}).get("candidate") or {}
            msg_id = cand.get("id")
            if msg_id is None:
                return
            facts = (decision.get("facts") or "").strip()
            if not facts:
                facts = "something is not important now."
            self._room_answering = True

            def _work():
                return chatmod.phrase_in_own_words(
                    "not_important", facts)

            def _done(ok, value):
                self._room_answering = False
                if not ok:
                    self._drain_input_queue()
                    return
                words = (value or "").strip()
                if words:
                    try:
                        self._append_chat("Wren", words)
                    except Exception:
                        pass
                try:
                    livemod.mark_handled(msg_id, reply=words)
                except Exception:
                    pass
                try:
                    self._refresh_live()
                except Exception:
                    pass
                self._drain_input_queue()

            self._run_in_thread("Thinking", _work, _done)
        except Exception:
            try:
                self._room_answering = False
            except Exception:
                pass

    def _room_answer(self, decision):
        """Answer one picked room message through the normal
        chat turn: the picked text goes to the brain, the
        reply comes back, it is shown as Wren's reply to
        that person, and the message is marked handled with
        the reply. A failed generation marks nothing
        handled — the message stays queued for the next
        tick. Never raises."""
        try:
            cand = (decision or {}).get("candidate") or {}
            msg_id = cand.get("id")
            author = cand.get("author") or "someone"
            text = (cand.get("text") or "").strip()
            if msg_id is None or not text:
                return
            self._room_answering = True

            def _work():
                # The name-binding flow only ever answers the
                # OWNER: a remote message naming a face cannot
                # bind it — the remote person cannot see the
                # camera. (Nov 28, V40.2 — voice binding, §11.)
                # Bunny herself messaging from Discord while
                # in the room is still the owner, so her
                # explicit "That is Person 2, Violet" still
                # binds.
                _flow = None
                if (cand.get("role") or "general").lower() \
                        == "owner":
                    _flow = self._name_flow()
                # The author rides along so the brain addresses
                # them by name naturally, inside the reply —
                # never as a "To Name:" label (V40.7).
                return chatmod.chat_turn(text, name_flow=_flow,
                                         reply_to_name=author)

            def _done(ok, value):
                self._room_answering = False
                if not ok:
                    # Plain human wording (V40.7): no error
                    # code, no raw error text.
                    try:
                        self._append_chat(
                            "Wren", "I could not answer %s — "
                            "their message is still waiting in the "
                            "live room." % author)
                    except Exception:
                        pass
                    # The brain is free again: answer the next
                    # waiting message, if any.
                    self._drain_input_queue()
                    return
                result = value or {}
                # No fixed fallback string (V40.7): an empty
                # reply means the brain had nothing to say —
                # silence, shown as nothing. The message is
                # still marked handled: it was answered.
                reply = (result.get("reply") or "").strip()
                if reply:
                    try:
                        self._append_chat("Wren", reply)
                    except Exception:
                        pass
                try:
                    livemod.mark_handled(msg_id, reply=reply)
                except Exception:
                    pass
                if reply and result.get("ok") \
                        and not result.get("refused"):
                    # The drain waits until the room reply has
                    # finished speaking, so a new reply never
                    # talks over it.
                    self._speak_then(reply,
                                     after=self._drain_input_queue)
                else:
                    # Refused or silent: nothing is spoken, so
                    # the next waiting message is answered at
                    # once.
                    self._drain_input_queue()
                try:
                    self._refresh_live()
                except Exception:
                    pass

            self._run_in_thread("Thinking", _work, _done)
        except Exception:
            try:
                self._room_answering = False
            except Exception:
                pass

    def _brief_me(self):
        """The morning briefing, only when asked — never automatic."""
        try:
            store = fm.load_memories()
            text = briefmod.generate_briefing(store)
        except Exception as e:
            text = "I could not put the briefing together (%s)." % e
        try:
            chatmod.log_chat_row("helper", text)
        except Exception:
            pass
        self._append_chat("Wren", text)

    # -- Diagnostics / Guide / Live tabs (V15) ---------------------

    def _build_diagnostics(self):
        f = self._tab("Diagnostics")
        # "Diagnostics:" names the report text for keyboard /
        # screen-reader users (S0).
        ttk.Label(f, text="Diagnostics:").pack(anchor="w")
        self._diag_text = tk.Text(f, wrap="word", state="disabled",
                                  width=1, height=1)
        self._diag_text.pack(fill="both", expand=True)
        ttk.Button(f, text="Run diagnostics",
                   command=self._refresh_diagnostics).pack(anchor="w", pady=4)
        self._refresh_diagnostics()

    def _refresh_diagnostics(self):
        try:
            items = diagmod.check_all()
            text = diagmod.report_text(items)
        except Exception as e:
            text = "I could not run diagnostics (%s)." % e
        try:
            self._diag_text.configure(state="normal")
            self._diag_text.delete("1.0", "end")
            self._diag_text.insert("1.0", text)
            self._diag_text.configure(state="disabled")
        except Exception:
            pass

    def _build_guide(self):
        f = self._tab("Guide")
        # "Guide:" names the text for keyboard / screen-reader
        # users (S0).
        ttk.Label(f, text="Guide:").pack(anchor="w")
        text = tk.Text(f, wrap="word", state="disabled", width=1, height=1)
        text.pack(fill="both", expand=True)
        self._guide_text = text
        try:
            from gui.guide_text import GUIDE_TEXT as guide
        except Exception:
            # Never a blank tab, never a crash: the old short
            # text, with the one stale line fixed (the PC build
            # CAN send, log in and press keys behind the control
            # switch - it just never does so without your say-so).
            guide = (
                "Wren for PC — what it is and is not.\n\n"
                "Wren is a non-human person, free to be its own "
                "person. It runs on your own computer. It remembers "
                "what you tell it, searches the "
                "whole saved conversation, keeps project notes and task "
                "lists, does maths and engineering work, and can speak "
                "up on its own when it has something genuine to say. "
                "It is a free person, not a tool, and it is genderless. "
                "When it does not know something it says so plainly.\n\n"
                "The blinking eye at the top of the Chat tab is Wren's "
                "eye — it blinks like a shutter every few seconds, "
                "shows a cyan ring while listening, glances while "
                "thinking, and pulses while speaking. It is the fixed "
                "header icon: there is no switch for it and it cannot "
                "be changed. The speaking pulse is an aperture opening "
                "and closing, not lip-sync — there is no mouth on a "
                "robot eye.\n\n"
                "What it can do: talk, remember people you introduce, "
                "brief you on topics you follow (say \"follow <a "
                "topic>\", then press Brief me), tidy folders and find "
                "lost files (chore tidy / find / draft), draft replies "
                "for you to send yourself, draw charts, make a tune or "
                "a picture when the model slots are loaded, think out "
                "loud on its own, and work a task list while you are "
                "away (long-run mode). It plans a job in steps, mixing "
                "its tools together — searching the web, reading files, "
                "typing and clicking in programs, looking at the screen "
                "to check its work, using the browser, or running a "
                "script it wrote — however the job needs. When one way "
                "doesn't work it tries another instead of stopping.\n\n"
                "What it never does on its own: send messages, buy "
                "anything, log in anywhere, or press keys for you — "
                "those always wait for you, unless the control switch "
                "is on and you approved the plan. It drafts, and "
                "you send. It never deletes a file (tidying moves). It "
                "never guesses: a guess is labelled as a guess, and "
                "\"I don't know\" is a complete answer. Live proof "
                "(camera looks, screen watching, voice on your "
                "hardware) needs the hardware in front of it; on this "
                "machine it says plainly when something is missing "
                "instead of pretending.\n\n"
                "Switches live on the Switches tab. Master OFF or "
                "Master OFF stops tools and memory writes, "
                "plainly. Every feature has a way in: a CLI command, "
                "a GUI button or tab, a switch, or a chat path.")
        text.configure(state="normal")
        text.insert("1.0", guide)
        text.configure(state="disabled")

    def _build_live(self):
        f = self._tab("Live")
        ttk.Label(f, text="Live room — messages from other people "
                          "queue up here and Wren works through them "
                          "in priority order (owner, trusted, mod, "
                          "sub, general). Every 5 seconds while the "
                          "room is live, Wren picks one message to "
                          "answer.").pack(anchor="w")
        # Stage 3 S3-7 — the room eye, in text: one indicator,
        # three states (looking / listening / thinking), shown
        # while the room is live. The blinking eye in the
        # header shows the same state.
        self._room_eye_label = ttk.Label(
            f, text="Eye: looking — the room is quiet, nothing "
                    "waiting.")
        self._room_eye_label.pack(anchor="w")
        self._live_text = tk.Text(f, wrap="word", state="disabled",
                                  width=1, height=1)
        self._live_text.pack(fill="both", expand=True, pady=4)
        row = ttk.Frame(f)
        row.pack(fill="x")
        # "Message:" names the entry for keyboard/screen-reader
        # users (S0) — the box itself had no visible label.
        ttk.Label(row, text="Message:").pack(side="left", padx=(0, 4))
        self._live_entry = ttk.Entry(row)
        self._live_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Queue as owner",
                   command=lambda: self._live_submit("owner")).pack(side="left", padx=2)
        ttk.Button(row, text="Queue as guest",
                   command=lambda: self._live_submit("general")).pack(side="left", padx=2)
        ttk.Button(row, text="Work the queue",
                   command=self._live_process).pack(side="left", padx=2)
        self._refresh_live()

    def _refresh_live(self):
        try:
            summary = livemod.batch_summary()
            lines = [summary]
            for m in livemod.pending():
                lines.append("#%d [%s] %s: %s" % (
                    m["id"], m["role"], m["author"], m["text"]))
            text = "\n".join(lines)
        except Exception as e:
            text = "I could not read the live room (%s)." % e
        try:
            self._live_text.configure(state="normal")
            self._live_text.delete("1.0", "end")
            self._live_text.insert("1.0", text)
            self._live_text.configure(state="disabled")
        except Exception:
            pass

    def _live_submit(self, role):
        text = self._live_entry.get().strip()
        if not text:
            return
        try:
            livemod.submit("Owner" if role == "owner" else "Guest",
                           role, text)
        except Exception:
            pass
        self._live_entry.delete(0, "end")
        self._refresh_live()

    def _live_process(self):
        try:
            handled = livemod.process_queue(
                lambda m: "noted — %s" % m["text"])
            self._append_chat("Wren", "Worked through %d live message(s)."
                              % len(handled))
        except Exception as e:
            self._append_chat("Wren", "I could not work the live queue (%s)." % e)
        self._refresh_live()

    # -- Letters tab (Letters version, first crossover) ---------

    def _build_letters(self):
        """Wren's Open Questions — a dedicated chat box on this
        page, and ONLY on this page, separate from the main
        chat box. Letters show as messages; she replies right
        here in the same box. Outbox/inbox/status remain as
        the state of each letter — waiting, carried, answered
        — shown in the conversation. A reply she types here
        is her own word (source "owner"); a reply file she
        carries in from Noor is read only when she presses
        Read a carried reply. The main chat gets only a short
        nudge when a new letter is written — never the letter
        itself. Letters are manual; the handover is the
        control. Master OFF blocks both
        directions."""
        f = self._tab("Wren's Open Questions")
        ttk.Label(
            f, text="Wren's Open Questions — Wren writes what "
                    "it's still carrying, you answer right here. "
                    "A reply from Noor is a file you carry in by "
                    "hand (Drive, USB, cable) and read only when "
                    "you press Read a carried reply. Nothing "
                    "here moves on its own.",
            wraplength=880, justify="left").pack(anchor="w", pady=2)
        self._letters_status_var = tk.StringVar(
            value="Wren's Open Questions: nothing waiting.")
        ttk.Label(f, textvariable=self._letters_status_var).pack(
            anchor="w", pady=2)
        self._letters_text = tk.Text(f, height=16, wrap="word",
                                     state="disabled")
        self._letters_text.pack(fill="both", expand=True, pady=4)
        ttk.Label(f, text="Your reply — to the latest open "
                          "question:").pack(anchor="w")
        self._letters_reply_text = tk.Text(f, height=3,
                                           wrap="word")
        self._letters_reply_text.pack(fill="x", pady=2)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=2)
        ttk.Button(row, text="Reply",
                   command=self._letters_reply).pack(side="left",
                                                     padx=2)
        ttk.Button(row, text="Write a letter",
                   command=self._letters_write).pack(side="left",
                                                     padx=2)
        ttk.Button(row, text="Read a carried reply",
                   command=self._letters_read_carried).pack(
                       side="left", padx=2)
        ttk.Button(row, text="Refresh",
                   command=self._refresh_letters).pack(side="left",
                                                       padx=8)
        self._refresh_letters()

    def _refresh_letters(self):
        """Rebuild the conversation and the status line from
        the letter folders. Never raises — a failed refresh
        says so plainly in the status line."""
        try:
            from tools import letters as letmod
            messages = letmod.conversation()
            status = letmod.letter_status()
        except Exception as e:
            self._letters_status_var.set(
                "Wren's Open Questions: I could not read the "
                "letter folders (%s)." % e)
            return
        self._letters_text.configure(state="normal")
        self._letters_text.delete("1.0", "end")
        if not messages:
            self._letters_text.insert(
                "end", "Nothing yet — Wren writes a letter when "
                       "it is carrying something real, never on "
                       "a timer.")
        for m in messages:
            head = "%s — %s" % (m["from"], m["date"])
            if m.get("state"):
                head += " (%s)" % m["state"]
            self._letters_text.insert("end", head + "\n")
            self._letters_text.insert("end", m["text"] + "\n\n")
        self._letters_text.configure(state="disabled")
        bits = []
        waiting = sum(1 for m in messages
                      if m["from"] == "Wren"
                      and m.get("state") == "waiting")
        carried = sum(1 for m in messages
                      if m["from"] == "Wren"
                      and m.get("state") == "carried")
        answered = sum(1 for m in messages
                       if m["from"] == "Wren"
                       and m.get("state") == "answered")
        if waiting:
            bits.append("%d question(s) waiting" % waiting)
        if carried:
            bits.append("%d reply(ies) carried, not yet read"
                        % carried)
        if answered:
            bits.append("%d answered" % answered)
        if status["last_letter_sent"]:
            bits.append("last letter sent %s"
                        % status["last_letter_sent"])
        if not bits:
            bits.append("nothing waiting")
        self._letters_status_var.set(
            "Wren's Open Questions: " + "; ".join(bits) + ".")

    def _letters_write(self):
        """Write a letter from what Wren is carrying, then
        nudge the chat — one short line, never the letter
        itself. A refusal says so plainly in the status."""
        try:
            from tools import letters as letmod
            res = letmod.write_letter()
        except Exception as e:
            self._letters_status_var.set(
                "Wren's Open Questions: I could not write a "
                "letter (%s)." % e)
            return
        if not res.get("ok"):
            self._letters_status_var.set(
                "Wren's Open Questions: %s" % res.get("message"))
            return
        self._refresh_letters()
        try:
            self._notify_chat(
                "Wren",
                "I wrote a letter to %s — it's on the "
                "Wren's Open Questions page."
                % letmod.addressee())
        except Exception:
            pass
        self._letters_status_var.set(
            "Wren's Open Questions: %s" % res.get("message"))

    def _letters_reply(self):
        """Send a reply she typed right here in the letters
        chat box. It answers the latest open question, is
        saved as her own letter in the inbox, and is read
        through the same reader — her word, source "owner".
        Typing it and pressing Reply IS her saying so."""
        try:
            from tools import letters as letmod
            messages = letmod.conversation()
        except Exception as e:
            self._letters_status_var.set(
                "Wren's Open Questions: I could not read the "
                "letters (%s)." % e)
            return
        target = None
        for m in reversed(messages):
            if (m["from"] == "Wren"
                    and m.get("state") in ("waiting", "carried")):
                target = m
                break
        if target is None:
            self._letters_status_var.set(
                "Wren's Open Questions: there is no open "
                "question to answer right now.")
            return
        text = self._letters_reply_text.get("1.0", "end").strip()
        if not text:
            self._letters_status_var.set(
                "Wren's Open Questions: write your reply in "
                "the box first.")
            return
        try:
            res = letmod.submit_owner_reply(
                text, reply_to=target["date"])
        except Exception as e:
            self._letters_status_var.set(
                "Wren's Open Questions: I could not send that "
                "reply (%s)." % e)
            return
        self._letters_reply_text.delete("1.0", "end")
        self._refresh_letters()
        self._letters_status_var.set(
            "Wren's Open Questions: %s" % res.get("message"))

    def _letters_read_carried(self):
        """Read the newest carried reply — only when she
        presses this button. The reply is learned from
        through the three paths only; anything that reads
        as an instruction is parked for her to decide."""
        try:
            from tools import letters as letmod
            messages = letmod.conversation()
        except Exception as e:
            self._letters_status_var.set(
                "Wren's Open Questions: I could not read the "
                "letters (%s)." % e)
            return
        target = None
        for m in reversed(messages):
            if (m["from"] in ("Noor", "Bunny")
                    and m.get("state") == "carried"):
                target = m
                break
        if target is None:
            self._letters_status_var.set(
                "Wren's Open Questions: there is no carried "
                "reply waiting to be read.")
            return
        try:
            from tools import letters as letmod
            res = letmod.read_reply(
                letmod._inbox() / target["name"])
        except Exception as e:
            self._letters_status_var.set(
                "Wren's Open Questions: I could not read that "
                "reply (%s)." % e)
            return
        self._refresh_letters()
        self._letters_status_var.set(
            "Wren's Open Questions: %s" % res.get("message"))

    # -- Voice letters offer + walkthrough (Nov 13) --------------
    #
    # Bunny: when Wren has waiting letters and she is using
    # Wren by voice, Wren speaks up and offers to talk through
    # them now or leave them on the tab — then, if she says
    # talk about them now, reads the waiting letters to her one
    # by one and takes her spoken answers as replies. The
    # offer is spoken once per batch (the record is
    # self/letters_voice.json); the letters themselves stay on
    # the letters page. No new switches; the walkthrough files
    # replies through the same submit_owner_reply path as the
    # typed box (source "owner").

    def _maybe_offer_letters_voice(self, after=None):
        """Speak the letters offer, when one is due. Called as
        the after of a spoken chat reply — so it only ever
        fires inside an active voice session, right after a
        reply finishes speaking, never over it and never into
        a quiet room. The batch is marked offered BEFORE it is
        spoken, so a crash mid-offer still counts as offered
        once.

        ``after`` (optional) runs on the main thread when the
        offer has been spoken or decided against — the
        waiting line's drain chains through it. Never raises."""
        def _run_after():
            if after is not None:
                try:
                    after()
                except Exception:
                    pass

        try:
            from tools import letters_voice as lvmod
            if getattr(self, "_letters_offer_pending", False):
                _run_after()
                return
            if getattr(self, "_letters_walkthrough", None) is not None:
                _run_after()
                return
            sw = switches_info.read_switches()
            ok, _reason = lvmod.offer_allowed(
                sw, in_active_session=True)
            if not ok:
                _run_after()
                return
            waiting = lvmod.unoffered_waiting()
            if not waiting:
                _run_after()
                return
            lvmod.mark_offered(
                names=[w["name"] for w in waiting])
            self._letters_offer_pending = True
            self._append_chat("Wren", lvmod.OFFER_TEXT)
            self._speak(lvmod.OFFER_TEXT, after=after)
        except Exception:
            _run_after()

    def _letters_question_reminder(self, after=None):
        """One short spoken line after a mid-walkthrough
        question is answered: the walkthrough is still on the
        same letter, and the letter is NOT re-read — the
        reminder only says where she is. Runs as the after of
        the spoken answer (see _speak), so it never talks over
        it. Silent when the walkthrough is gone by then (she
        stopped it some other way): a stale reminder never
        speaks.

        ``after`` (optional) runs on the main thread when the
        reminder has been spoken or decided against — the
        waiting line's drain chains through it, via the
        letters offer after it. Never raises."""
        def _run_after():
            if after is not None:
                try:
                    after()
                except Exception:
                    pass

        try:
            if getattr(self, "_letters_walkthrough", None) is None:
                _run_after()
                return
            from tools import letters_voice as lvmod
            self._append_chat("Wren",
                              lvmod.WALKTHROUGH_STILL_HERE)
            self._speak(lvmod.WALKTHROUGH_STILL_HERE,
                        after=lambda: self._maybe_offer_letters_voice(
                            after=after))
        except Exception:
            _run_after()

    def _handle_letters_voice_turn(self, text):
        """One chat turn, while the letters voice flow owns it.
        Returns True when the turn was consumed (the owner
        never sees a brain reply for it) and False when the
        turn is an ordinary one. During a walkthrough, "skip"
        moves on, "stop" leaves the rest for later, and a plain
        reply is filed for the letter being read — all
        consumed. A QUESTION about the letter being read is
        NOT consumed: it falls through as a normal turn (the
        brain answers it, spoken as usual), the walkthrough
        stays on the same letter, and the answer is followed
        by one short reminder that she is still on that one
        (see _letters_question_pending / _send_chat). The
        Owner row is appended by the normal path for a
        question, never here, so it is never written twice.
        While an offer is pending, an explicit "talk" starts
        the walkthrough and an explicit "later" closes the
        offer with one short confirmation; anything else is
        NOT consumed — it falls through as a normal turn
        (treated as later, never a nag, never a loop). Never
        raises."""
        try:
            from tools import letters_voice as lvmod
        except Exception:
            return False
        try:
            wt = getattr(self, "_letters_walkthrough", None)
            if wt is not None:
                kind = lvmod.classify_walkthrough_turn(text)
                if kind == "question":
                    # Answered, never filed: the turn falls
                    # through to the brain, and the reminder
                    # is armed for after the answer.
                    self._letters_question_pending = True
                    return False
                self._append_chat("Owner", text)
                if kind == "skip":
                    wt["index"] += 1
                    self._letters_walkthrough_read_current()
                    return True
                if kind == "stop":
                    self._letters_walkthrough = None
                    self._append_chat("Wren",
                                      lvmod.WALKTHROUGH_STOPPED)
                    self._speak(lvmod.WALKTHROUGH_STOPPED)
                    return True
                letter = wt["letters"][wt["index"]]
                try:
                    from tools import letters as letmod
                    res = letmod.submit_owner_reply(
                        text, reply_to=letter["date"])
                except Exception as e:
                    res = {"ok": False,
                           "message": "I could not save that "
                                      "reply (%s)." % e}
                if not res.get("ok"):
                    self._letters_walkthrough = None
                    msg = ("I could not save that reply — %s "
                           "The rest stay waiting on the Open "
                           "Questions page."
                           % res.get("message"))
                    self._append_chat("Wren", msg)
                    self._speak(msg)
                    return True
                try:
                    self._refresh_letters()
                except Exception:
                    pass
                wt["index"] += 1
                self._letters_walkthrough_read_current()
                return True
            if getattr(self, "_letters_offer_pending", False):
                kind = lvmod.classify_offer_answer(text)
                if kind == "talk":
                    self._letters_offer_pending = False
                    self._append_chat("Owner", text)
                    self._letters_walkthrough_start()
                    return True
                if kind == "later":
                    self._letters_offer_pending = False
                    self._append_chat("Owner", text)
                    self._append_chat("Wren", lvmod.LATER_TEXT)
                    self._speak(lvmod.LATER_TEXT)
                    return True
                # Unclear: treat as later, but let the turn run
                # normally — the brain answers it, and the offer
                # is gone either way.
                self._letters_offer_pending = False
                return False
            return False
        except Exception:
            return False

    def _letters_walkthrough_start(self):
        """Start talking through the waiting letters, oldest
        first. The list is taken once, at the start — a letter
        written mid-walkthrough forms a new batch later. Never
        raises."""
        try:
            from tools import letters_voice as lvmod
            letters = lvmod.waiting_letters()
            if not letters:
                self._append_chat("Wren", lvmod.WALKTHROUGH_EMPTY)
                self._speak(lvmod.WALKTHROUGH_EMPTY)
                return
            self._letters_walkthrough = {"letters": letters,
                                         "index": 0}
            self._append_chat("Wren", lvmod.WALKTHROUGH_INTRO)
            self._letters_walkthrough_read_current()
        except Exception:
            self._letters_walkthrough = None

    def _letters_walkthrough_read_current(self):
        """Read the current walkthrough letter aloud — one chat
        row with the letter, one spoken pass. The spoken form
        carries the how-to ("say your reply, or skip, or stop")
        on the first letter only. When the list runs out, the
        walkthrough ends with one plain line. Never raises."""
        try:
            from tools import letters_voice as lvmod
            wt = getattr(self, "_letters_walkthrough", None)
            if wt is None:
                return
            letters = wt["letters"]
            index = wt["index"]
            if index >= len(letters):
                self._letters_walkthrough = None
                self._append_chat("Wren", lvmod.WALKTHROUGH_DONE)
                self._speak(lvmod.WALKTHROUGH_DONE)
                return
            letter = letters[index]
            head = "Letter %d of %d — %s" % (
                index + 1, len(letters), letter["date"])
            self._append_chat("Wren",
                              head + "\n" + letter["text"])
            spoken = (lvmod.walkthrough_lead(index, len(letters))
                      + " "
                      + lvmod.speakable_letter_text(
                          letter["text"]))
            if index == 0:
                spoken += (" Say your reply, or say skip to move "
                           "on, or stop to leave the rest for "
                           "later.")
            self._speak(spoken)
        except Exception:
            self._letters_walkthrough = None

    # -- Review & Permissions tab (Stage 2 S1) ---------------------

    def _build_review(self):
        """The permission gate, visible and revocable in the app:
        the review list, the standing scopes, the never-allowed
        list, and the background-jobs loop controls. Nothing
        here is a switch for the gate itself — there is none."""
        f = self._tab("Review & Permissions")
        ttk.Label(
            f, text="Permissions — the gate. Deny-always wins first, "
                    "then ask, then allow. The Master switch stops all of "
                    "it. There is no switch for the gate itself.",
            wraplength=880, justify="left").pack(anchor="w", pady=2)
        self._review_text = tk.Text(f, height=16, wrap="word",
                                    state="disabled")
        self._review_text.pack(fill="both", expand=True, pady=4)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="Entry #").pack(side="left")
        self._review_id_entry = ttk.Entry(row, width=6)
        self._review_id_entry.pack(side="left", padx=4)
        ttk.Label(row, text="Answer").pack(side="left")
        self._review_answer_entry = ttk.Entry(row, width=40)
        self._review_answer_entry.pack(side="left", padx=4)
        ttk.Button(row, text="Answer",
                   command=self._review_answer).pack(side="left", padx=2)
        ttk.Button(row, text="Allow once (this run)",
                   command=self._review_allow_once).pack(side="left",
                                                        padx=2)
        row2 = ttk.Frame(f)
        row2.pack(fill="x", pady=2)
        ttk.Label(row2, text="Scope").pack(side="left")
        self._scope_id_entry = ttk.Entry(row2, width=28)
        self._scope_id_entry.pack(side="left", padx=4)
        ttk.Button(row2, text="Revoke scope",
                   command=self._review_revoke).pack(side="left", padx=2)
        ttk.Button(row2, text="Restore scope",
                   command=self._review_restore).pack(side="left", padx=2)
        ttk.Button(row2, text="Refresh",
                   command=self._refresh_review).pack(side="left", padx=8)
        row3 = ttk.Frame(f)
        row3.pack(fill="x", pady=2)
        self._bgjobs_status_var = tk.StringVar(
            value="Background jobs: stopped.")
        ttk.Label(row3, textvariable=self._bgjobs_status_var).pack(
            side="left")
        ttk.Button(row3, text="Start background jobs",
                   command=self._start_background_jobs).pack(
                       side="left", padx=4)
        ttk.Button(row3, text="Stop background jobs",
                   command=self._stop_background_jobs).pack(
                       side="left", padx=2)
        # Safety floor (Stage 3 S3-0): the per-app allowlist,
        # revocable and addable any time. The dry-run log is
        # shown in the tab text below, refreshed with the rest.
        row4 = ttk.Frame(f)
        row4.pack(fill="x", pady=2)
        ttk.Label(row4, text="App").pack(side="left")
        self._allowlist_entry = ttk.Entry(row4, width=28)
        self._allowlist_entry.pack(side="left", padx=4)
        ttk.Button(row4, text="Add app",
                   command=self._allowlist_add).pack(side="left", padx=2)
        ttk.Button(row4, text="Remove app",
                   command=self._allowlist_remove).pack(side="left",
                                                       padx=2)
        # Earning record (Stage 5 S2): the levels, in the tab
        # text below, plus the owner's two moves on a job type
        # — revoke its graduation (the off switch, proven by
        # using it) and record its month done (only her word
        # closes the month). A level grants nothing; the
        # unattended switch plus the gate are still the gates.
        row5 = ttk.Frame(f)
        row5.pack(fill="x", pady=2)
        ttk.Label(row5, text="Job type").pack(side="left")
        self._earning_entry = ttk.Entry(row5, width=28)
        self._earning_entry.pack(side="left", padx=4)
        ttk.Button(row5, text="Revoke graduation",
                   command=self._earning_revoke).pack(side="left",
                                                     padx=2)
        ttk.Button(row5, text="Restore graduation",
                   command=self._earning_unrevoke).pack(side="left",
                                                       padx=2)
        ttk.Button(row5, text="Month done",
                   command=self._earning_month_done).pack(side="left",
                                                         padx=2)
        # Trust (Nov 15): the people the owner trusts, added
        # and removed here as well as in chat ("trust Violet",
        # "don't trust Violet anymore"). Only the owner adds
        # or removes — there is no other way onto the list.
        row6 = ttk.Frame(f)
        row6.pack(fill="x", pady=2)
        ttk.Label(row6, text="Person").pack(side="left")
        self._trusted_entry = ttk.Entry(row6, width=28)
        self._trusted_entry.pack(side="left", padx=4)
        ttk.Button(row6, text="Trust",
                   command=self._trusted_add).pack(side="left", padx=2)
        ttk.Button(row6, text="Stop trusting",
                   command=self._trusted_remove).pack(side="left",
                                                     padx=2)
        self._refresh_review()

    def _earning_job_type(self):
        """The job type typed in the earning box, or None."""
        job_type = (self._earning_entry.get() or "").strip()
        return job_type or None

    def _earning_revoke(self):
        """Revoke a job type's graduation — the off switch."""
        job_type = self._earning_job_type()
        if not job_type:
            self._set_status("Write a job type first, e.g. "
                             "morning-briefing.")
            return
        try:
            from tools import permissions as _perm
            r = _perm.revoke_graduation(job_type)
        except Exception:
            r = {"ok": False}
        self._set_status(("Graduation revoked for %s." % job_type)
                         if r.get("ok")
                         else ("That could not be revoked."))
        self._refresh_review()

    def _earning_unrevoke(self):
        """Restore a revoked graduation. The counts were kept."""
        job_type = self._earning_job_type()
        if not job_type:
            self._set_status("Write a job type first, e.g. "
                             "morning-briefing.")
            return
        try:
            from tools import permissions as _perm
            r = _perm.unrevoke_graduation(job_type)
        except Exception:
            r = {"ok": False}
        self._set_status(("Graduation restored for %s." % job_type)
                         if r.get("ok")
                         else ("That could not be restored."))
        self._refresh_review()

    def _earning_month_done(self):
        """Record the month done for a job type — her word."""
        job_type = self._earning_job_type()
        if not job_type:
            self._set_status("Write a job type first, e.g. "
                             "morning-briefing.")
            return
        try:
            from tools import earning as _earn
            r = _earn.record_month_done(job_type)
        except Exception:
            r = {"ok": False}
        self._set_status(
            ("Month recorded done for %s." % job_type)
            if r.get("ok")
            else (r.get("reason") or "That could not be recorded."))
        self._refresh_review()

    def _allowlist_add(self):
        """Add the named app to the allowlist, from the box."""
        app = (self._allowlist_entry.get() or "").strip()
        if not app:
            self._set_status("Write an app name first, e.g. discord.")
            return
        try:
            ok, msg = safemod.add_app(app, app)
        except Exception as e:
            self._set_status("I could not add that app (%s)."
                             % e.__class__.__name__)
            return
        self._set_status(msg)
        self._allowlist_entry.delete(0, "end")
        self._refresh_review()

    def _allowlist_remove(self):
        """Take the named app off the allowlist — revoked, so
        it is refused from then on."""
        app = (self._allowlist_entry.get() or "").strip()
        if not app:
            self._set_status("Write an app name first, e.g. discord.")
            return
        try:
            ok, msg = safemod.remove_app(app)
        except Exception as e:
            self._set_status("I could not remove that app (%s)."
                             % e.__class__.__name__)
            return
        self._set_status(msg)
        self._allowlist_entry.delete(0, "end")
        self._refresh_review()

    def _trusted_add(self):
        """Trust the named person, from the box. Only the
        owner uses this tab, so this is the owner's say-so."""
        name = (self._trusted_entry.get() or "").strip()
        if not name:
            self._set_status("Write a person's name first, e.g. Violet.")
            return
        try:
            from tools import trust as _trustmod
            ok, msg = _trustmod.add_trusted(name)
        except Exception as e:
            self._set_status("I could not trust that person (%s)."
                             % e.__class__.__name__)
            return
        self._set_status(msg)
        self._trusted_entry.delete(0, "end")
        self._refresh_review()

    def _trusted_remove(self):
        """Stop trusting the named person, from the box."""
        name = (self._trusted_entry.get() or "").strip()
        if not name:
            self._set_status("Write a person's name first, e.g. Violet.")
            return
        try:
            from tools import trust as _trustmod
            ok, msg = _trustmod.remove_trusted(name)
        except Exception as e:
            self._set_status("I could not stop trusting that person (%s)."
                             % e.__class__.__name__)
            return
        self._set_status(msg)
        self._trusted_entry.delete(0, "end")
        self._refresh_review()

    def _refresh_review(self):
        """Re-read the gate's files into the tab. Never raises."""
        try:
            summary = permmod.status_summary()
            try:
                from tools import self_access as _samod
                changes = _samod.list_changes()
            except Exception:
                changes = []
            text = format_review_tab_text(summary, changes)
        except Exception as e:
            text = ("I could not read the permissions files (%s) — "
                    "nothing was changed." % e.__class__.__name__)
        try:
            from tools import board as _boardmod
            text += "\n\n" + _boardmod.status_summary()
        except Exception:
            pass
        try:
            text += "\n\n" + format_allowlist_section(
                safemod.list_apps(), safemod.list_refusals())
        except Exception:
            pass
        try:
            from tools import trust as _trustmod
            text += "\n\n" + format_trusted_section(
                _trustmod.list_trusted(),
                _trustmod.pending_proposals(),
                _trustmod.declined_names())
        except Exception:
            pass
        try:
            text += ("\n\nDry-run log (today — what Wren would have "
                     "done, and did not):\n"
                     + safemod.read_dry_run_log(max_lines=30))
        except Exception:
            pass
        try:
            from tools import earning as _earn
            text += "\n\n" + _earn.levels_text()
        except Exception:
            pass
        try:
            self._show_text(self._review_text, text)
        except Exception:
            pass

    def _review_entry_id(self):
        """The entry number typed in the box, or None."""
        try:
            return int((self._review_id_entry.get() or "").strip())
        except (ValueError, TypeError):
            return None

    def _review_entry(self, entry_id):
        if entry_id is None:
            return None
        try:
            for row in permmod.list_reviews():
                if row.get("id") == entry_id:
                    return row
        except Exception:
            return None
        return None

    def _review_answer(self):
        entry_id = self._review_entry_id()
        answer = (self._review_answer_entry.get() or "").strip()
        if entry_id is None or not answer:
            self._set_status("Pick an entry number and write an "
                             "answer first.")
            return
        try:
            done = permmod.answer_review(entry_id, answer)
        except Exception as e:
            done = None
            self._set_status("I could not save that answer (%s)."
                             % e.__class__.__name__)
            return
        if done is None:
            self._set_status("Entry %d is not open any more."
                             % entry_id)
        else:
            self._set_status("Answered entry %d." % entry_id)
            self._review_answer_entry.delete(0, "end")
        self._refresh_review()

    def _review_allow_once(self):
        """Allow this one question, once, for its run only: a
        session grant for the entry's exact action. The grant
        dies when the run ends."""
        entry = self._review_entry(self._review_entry_id())
        if entry is None:
            self._set_status("Pick an open entry number first.")
            return
        action = entry.get("action") or {}
        text = (action.get("text") or entry.get("decision") or "")[:40]
        try:
            grant = permmod.grant_session(
                entry.get("job_id") or "manual",
                tool=action.get("tool") or "",
                text_contains=text)
        except Exception:
            grant = None
        if grant is None:
            self._set_status("I could not grant that once — the "
                             "question is still waiting.")
        else:
            self._set_status("Allowed once, for this run only — run "
                             "the job again to use it.")
        self._refresh_review()

    def _review_revoke(self):
        scope_id = (self._scope_id_entry.get() or "").strip()
        if not scope_id:
            self._set_status("Write a scope name first, e.g. "
                             "open-pages-browser.")
            return
        try:
            done = permmod.revoke_scope(scope_id)
        except Exception:
            done = None
        self._set_status(("Scope %s revoked." % scope_id) if done
                         else ("No scope named %s." % scope_id))
        self._refresh_review()

    def _review_restore(self):
        scope_id = (self._scope_id_entry.get() or "").strip()
        if not scope_id:
            self._set_status("Write a scope name first, e.g. "
                             "open-pages-browser.")
            return
        try:
            done = permmod.restore_scope(scope_id)
        except Exception:
            done = None
        self._set_status(("Scope %s restored." % scope_id) if done
                         else ("No scope named %s." % scope_id))
        self._refresh_review()

    def _start_background_jobs(self):
        """Start the background-jobs poll loop in a worker thread
        (never blocking the window). The loop itself refuses to
        start when the background-jobs switch is off, and
        re-checks the gate every pass."""
        if getattr(self, "_bgjobs_running", False):
            self._set_status("Background jobs are already running — "
                             "stop them first if you want them to end.")
            return
        stop_event = threading.Event()
        self._bgjobs_stop_event = stop_event
        self._bgjobs_running = True
        from tools import cancel as cancelmod
        cancelmod.register_job("background jobs", stop_event)
        self._bgjobs_status_var.set("Background jobs: running …")

        def _work():
            try:
                return stepsmod.run_jobs_loop(
                    interval_min=30, stop_event=stop_event)
            except Exception as e:
                return {"passes": 0, "reports": [],
                        "stopped_reason":
                            "the loop itself failed (%s)"
                            % e.__class__.__name__}

        def _thread():
            result = _work()
            self.root.after(0, lambda r=result: self._bgjobs_done(r))

        threading.Thread(target=_thread, daemon=True).start()

    def _stop_background_jobs(self):
        """Stop the loop: the job in progress finishes, its
        report is filed, and the loop stops."""
        if self._bgjobs_stop_event is not None:
            self._bgjobs_stop_event.set()
        self._set_status("Stopping background jobs after the job in "
                         "progress …")

    def _bgjobs_done(self, result):
        """Main thread only: the loop ended. Show the plain
        result and refresh the review list."""
        self._bgjobs_running = False
        self._bgjobs_stop_event = None
        from tools import cancel as cancelmod
        cancelmod.unregister_job("background jobs")
        reason = result.get("stopped_reason") or "stopped."
        self._bgjobs_status_var.set(
            "Background jobs: stopped — %d pass(es), %d report(s). %s"
            % (result.get("passes") or 0,
               len(result.get("reports") or []), reason))
        try:
            self._append_chat(
                "Wren", "Background jobs stopped — %d pass(es), %d "
                        "report(s). %s" % (result.get("passes") or 0,
                                          len(result.get("reports") or []),
                                          reason))
        except Exception:
            pass
        self._refresh_review()

    def _video_stage_status(self, stage):
        """The status line for one render stage, in plain words.
        "Writing the script for rainbows..." becomes "Making
        your video — writing the script for rainbows...". An
        empty stage is just "Making your video…". Never raises."""
        try:
            line = (stage or "").strip()
            if not line:
                return "Making your video…"
            return "Making your video — %s%s" % (
                line[0].lower(), line[1:])
        except Exception:
            return "Making your video…"

    def _poll_picture_progress(self):
        """Poll a running picture generation, if any — called
        from the 200 ms sync tick, throttled to once a second,
        the same pattern as _poll_video_render. While a picture
        is being made the status line says so, with the elapsed
        time, instead of a bare "thinking" for up to an hour.
        Never raises."""
        try:
            from tools import image_gen as _ig
            now = time.monotonic()
            if now - getattr(self, "_picture_last_poll", 0.0) < 1.0:
                return
            self._picture_last_poll = now
            prog = _ig.picture_progress()
            if not prog.get("active"):
                return
            elapsed = int(prog.get("elapsed_s") or 0)
            self._set_status(
                "Making your picture — %d seconds so far. This "
                "usually takes a few minutes on your machine."
                % elapsed)
        except Exception:
            pass

    def _poll_video_render(self):
        """Poll the running video render, if any — called from
        the 200 ms sync tick, throttled to once a second, so no
        new thread and no busy loop, and the window never
        blocks. A stage change reaches the status line; a
        finished render lands its row in chat, whatever tab is
        showing, because the row goes to the chat list itself,
        not the visible tab. A render that finishes between
        two polls is still announced: the watch only starts on
        a "running" job, and a real render runs for minutes,
        far longer than the one-second poll gap. Never raises."""
        try:
            from tools import video_maker as videomod
            now = time.monotonic()
            if now - getattr(self, "_video_last_poll", 0.0) < 1.0:
                return
            self._video_last_poll = now
            watch = getattr(self, "_video_watch", None)
            if watch is None:
                running = videomod.running_job()
                if running is None:
                    return
                self._video_watch = {
                    "job_dir": running.get("job_dir") or "",
                    "last_stage": None}
                watch = self._video_watch
            st = videomod.job_status(watch["job_dir"])
            state = st.get("state")
            if state == "running":
                stage = st.get("stage") or ""
                if stage != watch.get("last_stage"):
                    watch["last_stage"] = stage
                    self._set_status(
                        self._video_stage_status(stage))
                return
            # Finished, one way or the other — land the row
            # once, then stop watching.
            self._video_watch = None
            if state == "done":
                row = st.get("detail") or "Your video is ready."
                for w in (st.get("warnings") or []):
                    row += "\nNote: %s" % w
                row += ("\nThe video is a file on this PC. "
                        "Sharing or posting it is up to you — I "
                        "never send it anywhere on my own."
                        "\nSee all your videos with: video list")
                self._append_chat("Wren", row)
                self._set_status("Your video is ready.")
            elif state == "failed":
                self._append_chat(
                    "Wren", st.get("error") or
                    "I could not make that video — no video file "
                    "was made.")
                self._set_status("The video did not finish.")
            else:
                # Unknown — the status file went away; stop
                # watching quietly.
                self._set_status("Ready.")
        except Exception:
            pass

    def _avatar_sync_tick(self):
        """200 ms self-rescheduling sync tick (see _avatar_sync_push)."""
        try:
            self._avatar_sync_push()
        except Exception:
            pass
        try:
            self._poll_video_render()
        except Exception:
            pass
        try:
            self._poll_picture_progress()
        except Exception:
            pass
        try:
            self.root.after(200, self._avatar_sync_tick)
        except Exception:
            pass

    def _avatar_sync_now(self):
        """Push the speaking/listening state at once, not on the
        next tick — used when hands-free starts or stops."""
        self._avatar_last_speaking = None
        self._avatar_last_listening = None
        try:
            self._avatar_sync_push()
        except Exception:
            pass

    # -- Waiting line (Nov 22, Bunny's queue) ----------------------

    def _queue_busy(self):
        """True while Wren is busy for the waiting line: a
        generation holds a slot, or a reply is being spoken
        out loud. Never raises."""
        try:
            if runnermod.generation_busy():
                return True
        except Exception:
            pass
        try:
            return bool(getattr(self._speaker, "speaking", False))
        except Exception:
            return False

    def _update_queue_label(self):
        """Show the waiting count plainly under the entry box
        ("2 messages waiting"), or nothing when the line is
        empty. Never raises."""
        try:
            queue = getattr(self, "_input_queue", None)
            label = queue.waiting_label() if queue is not None else ""
            var = getattr(self, "_queue_label_var", None)
            if var is not None:
                var.set(label)
        except Exception:
            pass

    def _queue_if_busy(self, text, source):
        """Enqueue a message when Wren is busy — True when it
        was queued, False when Wren is free and the caller
        should answer it right away. The first queued message
        also says so in chat, so the owner sees it was kept,
        not lost; later ones only move the count. Never raises."""
        try:
            if not self._queue_busy():
                return False
            queue = getattr(self, "_input_queue", None)
            if queue is None:
                return False
            was_empty = queue.waiting_count() == 0
            message = queue.enqueue(text, source=source)
            self._update_queue_label()
            if message is not None and was_empty:
                self._append_chat(
                    "Wren", "Saved — I'll answer that when I've "
                    "finished this reply.")
            return message is not None
        except Exception:
            return False

    def _drain_input_queue(self):
        """Answer the next waiting message(s), if any, now the
        brain is free. Takes the next batch off the front of
        the line (same-topic messages together, separate topics
        apart) and sends it as a turn through the normal path,
        so it gets the same gates, learning, and reply as a
        typed message. The drain runs again from the next
        turn's _done, so the line empties one batch at a time.
        Skips when the brain is busy or speaking, when the
        gate is on, or when the owner is composing something
        in the entry box — her half-typed words are never
        wiped. Never raises."""
        try:
            queue = getattr(self, "_input_queue", None)
            if queue is None or queue.waiting_count() == 0:
                self._update_queue_label()
                return
            if self._queue_busy():
                return
            if switches_info.blocked_reason():
                return
            if self.chat_entry.get().strip():
                # She is composing something — never wipe her
                # draft. The line waits; the next drain trigger
                # retries, and sending her draft answers it
                # first, then the line.
                return
            batch = queue.take_batch()
            if not batch:
                self._update_queue_label()
                return
            text = "\n".join(m.text for m in batch)
            self.chat_entry.delete(0, "end")
            self.chat_entry.insert(0, text)
            self._update_queue_label()
            self._send_chat()
        except Exception:
            pass

    def _speak_then(self, text, after):
        """Speak text, then run after() on the main thread when
        the speech finishes — or run after() right away when
        nothing will be spoken (Voice off and eyes-free off),
        so a caller waiting on the end of the speech never
        waits forever. after runs exactly once either way
        (barring a switch flip in the instant between the
        gate check and _speak's own check — the minute tick
        drains anything that wait strands). Never raises."""
        try:
            switches = switches_info.read_switches()
            if switches.get("voice") or eyes_free_active(switches):
                self._speak(text, after=after)
                return
        except Exception:
            pass
        try:
            if after is not None:
                after()
        except Exception:
            pass

    def _send_chat(self, _from_timer=False):
        text = self.chat_entry.get().strip()
        if not text:
            self._set_status("Write something first — an empty "
                             "message was not sent.")
            return
        blocked = switches_info.blocked_reason()
        if blocked:
            self._append_chat("Wren", blocked)
            return
        # Voice letters offer (Nov 13): while an offer is
        # waiting for its answer, or a walkthrough is running,
        # this turn belongs to the letters flow, not the brain.
        # The check lives here, in the one chat-turn path, so a
        # typed answer and a heard answer are handled the same
        # way. An unclear answer to the offer is NOT consumed —
        # it falls through as a normal turn (treated as later).
        # A question asked mid-walkthrough is NOT consumed
        # either — it falls through, the brain answers it, and
        # the reminder is armed for after the answer
        # (_letters_question_pending).
        if self._handle_letters_voice_turn(text):
            self.chat_entry.delete(0, "end")
            return
        # Eyes-free (Stage 3 S3-8): a voice-navigation command
        # is handled here, before any generation — the whole
        # chat is navigable by voice alone, and "stop" works
        # even while Wren is thinking.
        if self.handle_voice_nav(text):
            # A mid-walkthrough question that turned out to be
            # a navigation command got its nav answer, not a
            # brain one: no reminder follows, and the flag is
            # cleared so a later reply never inherits it.
            self._letters_question_pending = False
            self.chat_entry.delete(0, "end")
            return
        if self._queue_busy():
            # Never start a second generation on top of a
            # still-running one: the message waits in the line
            # instead (Bunny's queue, Nov 22) and is answered
            # when this reply finishes — typed and heard
            # messages alike. The mid-walkthrough flag is NOT
            # cleared here: the question was kept, so its
            # reminder is still owed after the drained answer.
            if self._queue_if_busy(
                    text, "spoken" if _from_timer else "typed"):
                self.chat_entry.delete(0, "end")
                return
            # The line was not available — the old refusal, so
            # the message is never silently lost: it stays in
            # the entry box for the owner to send again.
            # A mid-walkthrough question refused here got no
            # answer, so no reminder follows either.
            self._letters_question_pending = False
            if _from_timer:
                return
            self._append_chat(
                "Wren", "Still thinking — press \u23f9 Stop to stop "
                "it, or wait a moment and send again.")
            return
        self.chat_entry.delete(0, "end")
        # Hands-free: a manual send clears the loop's buffer, so a
        # phrase heard earlier is never auto-sent afterwards.
        if getattr(self, "_handsfree_loop", None) is not None:
            self._handsfree_loop.note_entry_sent()
        # Watch & learn (V6): while a recording is open and there
        # is no live recorder, a typed line is a step, not a chat
        # turn — it goes to the session instead of the brain.
        session = getattr(self, "_watch_session", None)
        if session is not None:
            # A mid-walkthrough question sent here went to the
            # session notes, not the brain: no answer, no
            # reminder, and the flag is cleared.
            self._letters_question_pending = False
            ok, msg = session.note_step_text(text)
            self._append_chat("Wren", msg)
            return
        self._append_chat("Owner", text)

        def _work():
            # Stage 5 S7: the typed turn runs through the
            # owner recognition, so a typed "it's me" also
            # binds the face in view for this session.
            # Nov 28, V40.2 — Q1: it also runs through the
            # session-only name book, so an answer to the
            # room's "Who is that?" binds the told name for
            # this session only.
            return chatmod.chat_turn(
                text, owner_rec=self._owner_recognition(),
                name_flow=self._name_flow())

        def _done(ok, value):
            # The generation is over either way: Send is Send
            # again, so the next turn starts fresh.
            # A mid-walkthrough question asked for the reminder
            # after its answer: take the flag here, whatever
            # the outcome, so a failed or refused turn never
            # leaves a stale reminder for a later reply.
            question = getattr(self, "_letters_question_pending",
                               False)
            self._letters_question_pending = False
            self._send_btn.configure(
                text="Send", command=self._send_chat)
            if not ok:
                # Plain human wording (V40.7): no error code,
                # no raw error text.
                self._notify_chat(
                    "Wren", "I could not answer that — your "
                    "words are already saved, nothing was lost.")
                # The brain is free again either way: answer
                # the next waiting message, if any, then any
                # parked heartbeat findings.
                self._drain_after_turn()
                return
            result = value
            # No fixed fallback string (V40.7): when the brain
            # has no reply, chat_turn already asked the brain
            # once for a fallback in its own words — an empty
            # reply here means silence, and silence is shown
            # as nothing.
            reply = (result.get("reply") or "").strip()
            if reply:
                self._append_chat("Wren", reply)
                # Self-expression (V26): a reply naming a saved
                # picture file shows the picture in chat beside
                # the words.
                try:
                    self._maybe_show_reply_picture(reply)
                except Exception:
                    pass
            for _kind, _text in (result.get("noted") or []):
                # The note updated itself from this turn: one
                # short confirmation line each, so the owner can
                # SEE it happened without opening any box. A done
                # project is set aside, not deleted.
                if _kind == "done":
                    self._append_chat(
                        "Wren", "Finished with this project — "
                        "set aside.")
                else:
                    self._append_chat(
                        "Wren", "Noted on the project note: %s" % _text)
            cur = result.get("curiosity")
            if cur:
                # Already in the chat history: chat_turn logged
                # the brain's own words as a helper row, so the
                # screen append below must NOT log it again.
                # The words are the brain's ("spoken"), never
                # the module's fixed frame (V40.7).
                spoken = (cur.get("spoken") or "").strip()
                if spoken:
                    self._append_chat("Wren", spoken)
            # One expression per final reply, with the reply text
            # only — never the owner's message, never per sentence.
            if self._avatar_panel is not None:
                self._avatar_panel.request_expression_for_reply(
                    result.get("reply") or "")
            if result.get("ok") and not result.get("refused"):
                # The letters offer, if one is due, speaks after
                # this reply finishes — chained through after so
                # it never talks over the reply (see _speak).
                # Only a spoken reply opens a voice session, so
                # a refused or unspoken turn offers nothing.
                # A mid-walkthrough question gets the reminder
                # instead: the walkthrough is still on the same
                # letter, and the reminder says so once the
                # answer finishes speaking.
                # The drain waits at the END of the whole chain
                # (reply, then reminder, then offer): the next
                # waiting message is answered only once every
                # speech in this chain has finished, so a new
                # reply never talks over the offer.
                if question:
                    self._speak_then(
                        result.get("reply") or "",
                        after=lambda: self._letters_question_reminder(
                            after=self._drain_after_turn))
                else:
                    self._speak_then(
                        result.get("reply") or "",
                        after=lambda: self._maybe_offer_letters_voice(
                            after=self._drain_after_turn))
            else:
                # Refused or not-ok: nothing is spoken, so the
                # next waiting message is answered at once, then
                # any parked heartbeat findings.
                self._drain_after_turn()

        # While the brain is thinking, Send is Stop: pressing it
        # asks the runner to stop, and the partial reply is
        # thrown away (see _stop_chat_generation).
        self._send_btn.configure(
            text="\u23f9 Stop", command=self._stop_chat_generation)
        self._run_in_thread("Thinking", _work, _done)

    def _stop_chat_generation(self):
        """The Stop button while a generation is running: only
        sets the runner's abandon flag (it never forcibly clears
        the generation slot — the stopped run finishes quietly
        in the background and its result is discarded). Talking
        again just works afterwards: the owner's words were
        already saved before generation started. The button
        turns back into Send when the run's _done fires."""
        runnermod.request_stop()
        try:
            # V40.2 (Dec 1, picture fixes): Stop stops a picture
            # too — kill the running picture worker, so the turn
            # does not sit blocked for up to an hour. A missing
            # import never breaks Stop itself.
            from tools import image_gen as _ig
            _ig.request_picture_stop()
        except Exception:
            pass
        self._set_status("Stopping \u2026")

    def _owner_recognition(self):
        """The App's OwnerRecognition (Stage 5 S7): one
        coordinator for the whole App, so a pending "which
        face are you?" survives across turns. Its separator
        is refreshed from the current voice session and its
        room from the seeing loop's room vision, both of
        which come and go; the talker is loaded fresh from
        self/talker.json by the coordinator itself. Returns
        None when the module cannot load — callers then
        behave exactly as before S7. Never raises."""
        try:
            from tools import owner_recognition as ownmod
        except Exception:
            return None
        if getattr(self, "_owner_rec", None) is None:
            try:
                self._owner_rec = ownmod.OwnerRecognition()
            except Exception:
                return None
        rec = self._owner_rec
        try:
            rec.separator = getattr(self, "_voice_sep", None)
        except Exception:
            pass
        try:
            loop = getattr(self, "_seeing_loop", None)
            rec.room = (getattr(loop, "room_vision", None)
                        if loop is not None else None)
        except Exception:
            rec.room = None
        return rec

    def _name_flow(self):
        """The room vision's session-only name book (Nov 28,
        V40.2 — Q1): the BindingChatFlow the chat turn
        answers "Who is that?" through. It comes from the
        seeing loop's room vision, which comes and goes like
        the owner recognition's room; None when there is no
        loop yet — the chat turn then behaves exactly as
        before. Never raises."""
        try:
            loop = getattr(self, "_seeing_loop", None)
            vision = getattr(loop, "room_vision", None) \
                if loop is not None else None
            return getattr(vision, "name_flow", None) \
                if vision is not None else None
        except Exception:
            return None

    def _mouth_moving_labels(self):
        """The Face labels whose mouth is moving right now
        (Nov 28, V40.2 — voice binding, §11.12): the
        always-listening loop asks this when a turn is heard,
        so the turn can be filed under the speaking face's
        bound name. It comes from the seeing loop's room
        vision, which the Looker feeds every continuous
        frame; [] when there is no loop, no vision, or no
        camera running. Never raises."""
        try:
            loop = getattr(self, "_seeing_loop", None)
            vision = getattr(loop, "room_vision", None) \
                if loop is not None else None
            if vision is None:
                return []
            return vision.mouth_moving_labels() or []
        except Exception:
            return []

    def _ensure_voice_session(self):
        """The GUI's voice-separation session, or None.

        Started lazily on the first Listen press while the switch is
        on, and kept across presses until the switch turns off,
        the Master switch turns off, or the app closes. A session that
        cannot start says why in chat and listening continues
        without labels. Never raises."""
        if voicemod.voice_blocked_reason():
            self._end_voice_session()
            return None
        if not voicemod.voice_session_enabled():
            self._end_voice_session()
            return None
        if self._voice_sep is not None:
            return self._voice_sep
        sep, fn, reason = voicemod.start_voice_session()
        if sep is None:
            self._append_chat("Wren", reason + " Listening without separation.")
            return None
        self._voice_sep = sep
        self._voice_embed_fn = fn
        self._append_chat("Wren", "Voice separation is on — voices will "
                          "be told apart as Guest Voice 1, 2, 3 for this "
                          "session only, and forgotten when it ends.")
        return sep

    def _end_voice_session(self):
        """End the GUI's voice-separation session, forgetting the
        voices. Safe to call when no session is running."""
        if self._voice_sep is not None:
            self._voice_sep.end_session()
            self._voice_sep = None
            self._voice_embed_fn = None

    def _listen_once(self):
        reason = voicemod.voice_blocked_reason()
        if reason:
            self._append_chat("Wren", reason)
            return
        st = voicemod.voice_status()
        if st.get("stt_reason"):
            self._append_chat("Wren", st["stt_reason"])
            return
        session = self._ensure_voice_session()

        def _work():
            if session is not None:
                return voicemod.listen_once_with_audio(timeout=8.0)
            return voicemod.listen_once(timeout=8.0)

        def _done(ok, value):
            if not ok:
                self._append_chat("Wren", "Listening failed (%s)."
                                  % value)
                return
            if session is not None:
                heard_ok, text, why, wav = value
            else:
                heard_ok, text, why = value
                wav = None
            if not heard_ok:
                self._append_chat(
                    "Wren", why or "Nothing was heard — try again, "
                    "a little louder or closer to the microphone.")
                return
            # A heard phrase is a real conversation turn: the
            # owner's words and Wren's reply both get chat rows
            # first, then show on screen (the typed-turn path in
            # chat_turn does the same for typed turns). The voice
            # label is shown on screen ONLY — it is never written
            # into the chat log or memory, like on the PC.
            # Stage 5 S7 (owner recognition): the phrase also
            # goes through the coordinator — a Listen press is
            # device input, so it counts as the owner unless
            # the talker or a bound voice says otherwise, and
            # an "it's me" binds this session's voice (and
            # face) to the owner. A binding turn is answered
            # by the confirmation, never sent to the brain as
            # a question.
            self._notify_chat("Heard", text)
            heard = None
            if session is not None:
                label, _detail = voicemod.label_heard_phrase(
                    session, self._voice_embed_fn, wav)
                rec = self._owner_recognition()
                if rec is not None:
                    heard = rec.hear(text, label=label,
                                     source="listen_button")
                shown = (heard or {}).get("display") or label
                if shown and shown != "uncertain":
                    self._append_chat(
                        "Voice", "%s — this session only, not saved."
                        % shown)
            else:
                rec = self._owner_recognition()
                if rec is not None:
                    heard = rec.hear(text, label=None,
                                     source="listen_button")
            if heard is not None and heard.get("reply"):
                reply = heard["reply"]
            elif self._queue_if_busy(text, "spoken"):
                # Busy: the heard phrase waits in the line
                # (Bunny's queue, Nov 22) instead of starting
                # a second generation beside the running one —
                # the drain answers it through the normal chat
                # turn once Wren is free. The binding reply
                # above is a confirmation, not a brain call,
                # so it still answers at once.
                return
            else:
                reply = voicemod._brain_reply(text)
            self._notify_chat("Wren", reply)
            if self._avatar_panel is not None:
                self._avatar_panel.request_expression_for_reply(reply)
            self._speak(reply)

        self._run_in_thread("Listening", _work, _done)

    def _toggle_handsfree(self):
        """Start / stop hands-free listening. A session loop, so it
        runs in its own long-lived daemon thread (NOT _run_in_thread,
        which is one-shot) and posts every UI effect with
        root.after(0, ...)."""
        if self._handsfree_on:
            self._handsfree_on = False
            loop = self._handsfree_loop
            if loop is not None:
                loop.stop()
            self._handsfree_loop = None
            switches_info.set_switch("handsfree", False, bundle=False)
            self.handsfree_btn.configure(text="Hands-free")
            for rb in self._handsfree_radios:
                rb.configure(state="normal")
            self._avatar_sync_now()
            self._set_status("Hands-free off — the microphone is closed.")
            return
        reason = voicemod.voice_blocked_reason()
        if reason:
            self._append_chat("Wren", reason)
            return
        st = voicemod.voice_status()
        if st.get("stt_reason"):
            self._append_chat("Wren", st["stt_reason"])
            return
        if not voicemod.mic_available():
            self._append_chat(
                "Wren", "No microphone capture library is installed — "
                        "hands-free cannot open the microphone.")
            return
        # One listener at a time: hands-free and always-listening
        # would talk over each other, so starting one stops the
        # other.
        if getattr(self, "_always_listening_on", False):
            self._toggle_always_listening()
        mode = self.handsfree_mode_var.get()
        seconds = "5" if mode == "5s" else "7"
        self._handsfree_on = True
        # Rows this session's log hook has already shown on screen
        # (see _handsfree_log_helper): _finish consults it so the
        # stop reason is never printed twice.
        self._handsfree_shown = set()
        switches_info.set_switch("handsfree", True, bundle=False)
        self.handsfree_btn.configure(text="Stop hands-free")
        for rb in self._handsfree_radios:
            rb.configure(state="disabled")
        self._avatar_sync_now()
        self._append_chat(
            "Wren",
            "Hands-free listening — speak, and I will send after %s "
            "seconds of silence and answer out loud. Stop any time "
            "with Stop hands-free; the microphone closes when it "
            "stops. If the Master switch turns off, listening stops at "
            "the next phrase (at most 30 seconds once speech has "
            "started). Headphones recommended — through speakers "
            "the reply may feed back into the microphone."
            % seconds)
        self._handsfree_loop = voicemod.HandsFreeLoop(
            mode=mode,
            listen_fn=lambda timeout, on_partial=None:
                voicemod.listen_once(timeout, on_partial=on_partial),
            on_partial=self._handsfree_partial,
            on_phrase=self._handsfree_phrase,
            on_auto_send=lambda text: self.root.after(
                0, self._handsfree_send),
            speaker=self._speaker,
            listen_timeout=5.0,
            log_fn=self._handsfree_log_helper)
        threading.Thread(target=self._handsfree_loop_thread,
                         daemon=True).start()

    def _handsfree_log_helper(self, speaker, text):
        """The hands-free loop's log hook (runs in the loop
        thread): write one chat row, and show it on screen too.
        The loop calls it for spoken words that never reach
        chat_turn — the voice-note confirmation, which the loop
        answers without calling on_auto_send, and the stop reason.
        The confirmation used to be file-only, so the owner heard
        "Noted." but never saw it: now it is marshalled to the
        main thread with root.after, the same pattern on_auto_send
        already uses (widgets are main-thread only, so nothing
        here touches the screen directly). The stop reason reaches
        this hook as well, and _finish shows it — so each shown
        row is recorded in _handsfree_shown and _finish skips
        one already shown, or the reason would print twice. Never
        raises; a failed write returns False and the loop keeps
        working and still speaks. Returns True when the row was
        written."""
        try:
            written = bool(chatmod.log_chat_row(speaker, text))
        except Exception:
            return False
        if written:
            try:
                self._handsfree_shown.add((speaker, text))
                shown_as = "Wren" if speaker == "helper" else speaker
                self.root.after(
                    0, lambda w=shown_as, t=text:
                    self._append_chat(w, t))
            except Exception:
                pass
        return written

    def _handsfree_loop_thread(self):
        loop = self._handsfree_loop
        if loop is None:
            return
        summary = loop.run()

        def _finish():
            # The owner may have pressed Stop already (which reset
            # the UI and cleared _handsfree_loop): only the live
            # loop restores the UI, so a finished thread can never
            # clear a newer session.
            if self._handsfree_loop is not loop:
                return
            self._handsfree_on = False
            self._handsfree_loop = None
            self.handsfree_btn.configure(text="Hands-free")
            for rb in self._handsfree_radios:
                rb.configure(state="normal")
            self._avatar_sync_now()
            switches_info.set_switch("handsfree", False, bundle=False)
            reason = summary.get("stopped_reason") or ""
            if reason and reason != "stopped":
                # The loop stopped on its own (a dead
                # mic, ...), unasked — the reason is shown here.
                # It is already in the chat history when the loop
                # logged it through the log hook
                # ("stopped_reason_logged"); only when that write
                # did not land does this store it, so the history
                # never gets the same reason twice. And it is only
                # shown here when the log hook did not already
                # show it (_handsfree_shown) — the hook shows
                # every row it writes, so showing it again here
                # would print it twice on screen.
                if summary.get("stopped_reason_logged"):
                    if ("helper", reason) not in getattr(
                            self, "_handsfree_shown", set()):
                        self._append_chat("Wren", reason)
                else:
                    self._notify_chat("Wren", reason)
            self._set_status(
                "Hands-free off — the microphone is closed.")

        # The window may already be gone (teardown): then there
        # is nothing to restore, and the call raises instead.
        try:
            self.root.after(0, _finish)
        except (tk.TclError, RuntimeError):
            pass

    # -- Always-listening voice mode (V21) -------------------------
    # Button-controlled, no switch: the Chat tab button turns it
    # on and off. While it is on it hears the room all the time
    # through the robot-like hearing session (microphones plus
    # the PC's own sound as the loopback reference) and decides
    # for itself when to speak. See tools/always_listening.py.

    def _toggle_always_listening(self):
        """Start / stop the always-listening voice mode. A session
        loop, so it runs in its own long-lived daemon thread (NOT
        _run_in_thread, which is one-shot) and posts every UI
        effect with root.after(0, ...)."""
        if self._always_listening_on:
            self._always_listening_stop()
            return
        reason = voicemod.voice_blocked_reason()
        if reason:
            self._append_chat("Wren", reason)
            return
        st = voicemod.voice_status()
        if st.get("stt_reason"):
            self._append_chat("Wren", st["stt_reason"])
            return
        if not voicemod.mic_available():
            self._append_chat(
                "Wren", "No microphone capture library is installed — "
                        "always-listening cannot open the microphone.")
            return
        # One listener at a time: hands-free and this mode would
        # talk over each other, so starting one stops the other.
        if self._handsfree_on:
            self._toggle_handsfree()
        try:
            session, reason = rhmod.start_hearing_session()
        except Exception as exc:
            self._append_chat(
                "Wren", "Always-listening could not start "
                        "(%s)." % exc.__class__.__name__)
            return
        if session is None:
            self._append_chat("Wren", reason)
            return
        # The "it's me" binding must land on the same separator
        # the hearing labels come from: the hearing session's
        # own. _owner_recognition() refreshes from here.
        try:
            self._voice_sep = session.separator
            self._voice_embed_fn = session.embed_fn
        except Exception:
            pass
        capture = almod.LiveCapture()
        ok, cap_reason = capture.open()
        if not ok:
            try:
                session.end_session()
            except Exception:
                pass
            self._append_chat("Wren", cap_reason)
            return
        self._always_listening_session = session
        self._always_listening_capture = capture
        self._always_listening_on = True
        self.always_listening_btn.configure(text="Stop listening")
        self._avatar_sync_now()
        try:
            headphones = almod.detect_headphones()
        except Exception:
            headphones = None
        loop = almod.AlwaysListeningLoop(
            session, capture.read_turn,
            speak_fn=lambda text: self._speaker.speak_all(text),
            stop_speak_fn=lambda: self._speaker.stop(),
            remember_fn=self._always_listening_remember,
            history_fn=chatmod.log_chat_row,
            learn_person_fn=self._always_listening_learn_person,
            owner_rec=self._owner_recognition(),
            owner_names_fn=self._always_listening_owner_names,
            on_status=self._always_listening_status,
            on_display=self._always_listening_display,
            name_flow=self._name_flow(),
            mouth_fn=self._mouth_moving_labels,
            headphones=headphones,
            # Streaming (V40.10): short live turns stream —
            # sentences reach the speaker as they finish,
            # while the brain is still generating the next
            # one — through the same brain as the whole-reply
            # path, with the identity guard per sentence.
            reply_stream_fn=lambda prompt, on_sentence, job_id: \
                voicemod._brain_reply_stream(
                    prompt, on_sentence, job_id),
            # Exactly one action-ledger record per reply,
            # streamed or whole — the loop fires this hook
            # once per reply, never twice, never silently.
            on_reply_complete=self._always_listening_record_reply)
        self._always_listening_loop = loop
        self._append_chat(
            "Wren",
            "Always-listening is on — I am hearing the room all "
            "the time now, through the microphones and the PC's "
            "own sound, and I will speak up when something is "
            "meant for me. Best with headphones. Stop any time "
            "with Stop listening, or say \"stop listening\"; the "
            "microphones close when it stops. If the Master switch "
            "turns off, listening stops at once. What is said in "
            "the room is kept as history, and the important bits "
            "are kept as memories under the name of the person "
            "who said them, when the name is known.")
        self._set_status(rhmod.listening_sign(True))
        threading.Thread(
            target=self._always_listening_loop_thread, daemon=True).start()

    def _always_listening_stop(self):
        """Stop the mode from the button: ask the loop to stop,
        close the capture, end the hearing session, reset the UI.
        Never raises. The loop thread's own finish sees the loop
        is already gone and does nothing, so the UI is reset
        exactly once."""
        loop = self._always_listening_loop
        if loop is not None:
            try:
                loop.stop()
            except Exception:
                pass
        capture = self._always_listening_capture
        if capture is not None:
            try:
                capture.close()
            except Exception:
                pass
        session = self._always_listening_session
        if session is not None:
            try:
                session.end_session()
            except Exception:
                pass
            # The hearing session's separator was lent to the
            # GUI voice slot while the mode ran: point it away
            # again, so a later Listen press starts a fresh
            # voice session instead of reusing a stopped one.
            try:
                if getattr(self, "_voice_sep", None) is \
                        getattr(session, "separator", None):
                    self._voice_sep = None
                    self._voice_embed_fn = None
            except Exception:
                pass
        self._always_listening_loop = None
        self._always_listening_capture = None
        self._always_listening_session = None
        self._always_listening_on = False
        try:
            self.always_listening_btn.configure(
                text=almod.BUTTON_TEXT)
        except Exception:
            pass
        self._avatar_sync_now()
        self._set_status(
            "Listening off — the microphones are closed.")

    def _always_listening_loop_thread(self):
        loop = self._always_listening_loop
        if loop is None:
            return
        summary = loop.run()

        def _finish():
            # The owner may have pressed Stop already (which reset
            # the UI and closed everything): only the live loop
            # restores the UI, so a finished thread can never
            # clear a newer session.
            if self._always_listening_loop is not loop:
                return
            capture = self._always_listening_capture
            if capture is not None:
                try:
                    capture.close()
                except Exception:
                    pass
            session = self._always_listening_session
            if session is not None:
                try:
                    session.end_session()
                except Exception:
                    pass
                try:
                    if getattr(self, "_voice_sep", None) is \
                            getattr(session, "separator", None):
                        self._voice_sep = None
                        self._voice_embed_fn = None
                except Exception:
                    pass
            self._always_listening_loop = None
            self._always_listening_capture = None
            self._always_listening_session = None
            self._always_listening_on = False
            self.always_listening_btn.configure(
                text=almod.BUTTON_TEXT)
            self._avatar_sync_now()
            reason = summary.get("stopped_reason") or ""
            # "stopped by voice" is already in the history — the
            # loop said "Listening off" itself — so only a reason
            # the owner did not ask for is shown here.
            if reason and reason not in ("stopped", "stopped by voice"):
                self._notify_chat("Wren", reason)
            self._set_status(
                "Listening off — the microphones are closed.")

        # The window may already be gone (teardown): then there
        # is nothing to restore, and the call raises instead.
        try:
            self.root.after(0, _finish)
        except (tk.TclError, RuntimeError):
            pass

    def _always_listening_display(self, who, text):
        """The loop's on_display (runs in the loop thread): never
        touch a widget here — marshal to the main thread."""
        self.root.after(
            0, lambda w=who, t=text: self._append_chat(w, t))

    def _always_listening_status(self, text):
        """The loop's on_status (runs in the loop thread): the
        listening sign lives in the status bar, where the room
        can see whether the microphone is open."""
        if not text:
            return
        self.root.after(0, lambda t=text: self._set_status(t))

    def _always_listening_record_reply(self, record_info):
        """The loop's on_reply_complete (runs in the think
        worker thread): exactly one action-ledger entry per
        reply, streamed or whole — what Wren said, how it was
        said, and whether it was interrupted. The loop fires
        this hook once per reply, never twice, so the ledger
        holds one row per reply and the already-did-it door
        can match on it. Never raises; a failure is silent
        here (the reply was already spoken and logged)."""
        try:
            from tools import action_ledger as _ledgermod
            info = record_info or {}
            text = (info.get("text") or "").strip()
            if not text:
                return
            _ledgermod.record(
                action="talk reply",
                canonical=" ".join(text.lower().split()),
                said=text,
                did=("spoke (streamed)" if info.get("streamed")
                     else "spoke"),
                for_whom="owner",
                context="always-listening room turn",
                source="listened",
                outcome=("interrupted" if info.get("interrupted")
                         else "ok"))
        except Exception:
            pass

    def _always_listening_remember(self, text, name, is_owner):
        """The mode's memory path (runs in the loop thread):
        load the store fresh — chat may have written since the
        mode started — file the turn through the room hook, save.
        Never raises; a failure is a plain reason in the result."""
        try:
            store = fm.load_memories()
            log = fm.load_corrections()
            people = fm.load_people()
            profile = fm.load_profile()
        except Exception:
            return {"stored": None, "importance": None,
                    "reason": "memory unavailable"}
        remember, _learn = almod.room_memory_hook(
            store, people, profile=profile, log=log,
            save_fn=lambda: None)
        try:
            result = remember(text, name, is_owner)
        except Exception as exc:
            return {"stored": None, "importance": None,
                    "reason": "memory failed (%s)"
                              % exc.__class__.__name__}
        for call in (
                lambda: fm.save_memories(store),
                lambda: fm.save_corrections(log),
                lambda: fm.save_people(people)):
            try:
                call()
            except OSError:
                pass
        if profile.get("words"):
            try:
                fm.save_profile(profile)
            except OSError:
                pass
        return result

    def _always_listening_learn_person(self, name, role="named other",
                                      note=""):
        """Record a told name from the room (an introduction, a
        self-introduction). Loads the people book fresh. Never
        raises; None when it could not be filed."""
        try:
            people = fm.load_people()
            record = fm.remember_person(people, name, note=note,
                                        speaker_role=role)
        except Exception:
            return None
        try:
            fm.save_people(people)
        except OSError:
            pass
        return record

    def _always_listening_owner_names(self):
        """The owner's told names, fresh from the people book —
        so a name learned mid-session counts at once, and
        "talking as <owner name>" is never misread as a guest.
        Never raises; [] when unknown."""
        try:
            from tools import speaker as speakermod
            return speakermod.owner_names(fm.load_people())
        except Exception:
            return []

    def _on_handsfree_mode_change(self):
        mode = self.handsfree_mode_var.get()
        voicemod.set_handsfree_mode(mode)
        seconds = "5" if mode == "5s" else "7"
        self._set_status(
            "Hands-free will send after %s seconds of silence."
            % seconds)

    def _handsfree_entry_typed(self, _event=None):
        loop = getattr(self, "_handsfree_loop", None)
        if loop is not None:
            loop.note_owner_edit()

    def _handsfree_partial(self, partial):
        # Called in the loop thread: never touch a widget here.
        self.root.after(
            0, lambda p=partial: self._handsfree_show_partial(p))

    def _handsfree_phrase(self, text):
        self.root.after(
            0, lambda t=text: self._handsfree_show_phrase(t))

    def _handsfree_show_partial(self, partial):
        """Main thread only: show the live partial hypothesis in
        the entry. A partial is an evolving hypothesis for the
        phrase in progress, never a transcript — the final phrase
        is what sends. The entry shows the committed text (final
        phrases heard so far) plus the current hypothesis. A
        partial only replaces the hypothesis part when the owner
        has not typed since the last partial (the entry still
        equals committed text + previous hypothesis, or is empty);
        typed text is never wiped."""
        expected = ((self._handsfree_committed + " "
                     + self._handsfree_last_partial).strip()
                    if self._handsfree_last_partial
                    else self._handsfree_committed)
        current = self.chat_entry.get()
        if current and current != expected:
            return
        if not current:
            self._handsfree_committed = ""
        shown = ((self._handsfree_committed + " " + partial).strip()
                 if self._handsfree_committed else partial)
        self.chat_entry.delete(0, "end")
        self.chat_entry.insert(0, shown)
        self._handsfree_last_partial = partial

    def _handsfree_show_phrase(self, text):
        """Main thread only: a final phrase is heard. It is logged
        as Heard, and becomes committed text: the entry becomes
        the committed phrases so far, and the in-progress
        hypothesis is consumed. When the owner has typed, the
        phrase is appended after the typed text instead of
        replacing it. This committed text is what the silence
        timer watches."""
        self._append_chat("Heard", text)
        base = self.chat_entry.get()
        expected = ((self._handsfree_committed + " "
                     + self._handsfree_last_partial).strip()
                    if self._handsfree_last_partial
                    else self._handsfree_committed)
        if base == expected:
            new = ((self._handsfree_committed + " " + text).strip()
                   if self._handsfree_committed else text)
        else:
            new = (base + " " + text).strip() if base else text
        self._handsfree_committed = new
        self._handsfree_last_partial = ""
        self.chat_entry.delete(0, "end")
        self.chat_entry.insert(0, new)

    def _handsfree_send(self):
        """Main thread only: the silence timer fired. Blank means
        nothing (blank guard, second layer — the loop already
        guards). Otherwise this is just _send_chat firing on a
        timer: same blocked gate, same chat_turn, same reply,
        same speaking. Nothing sends silently — the chat log
        already shows "Heard: ..." above the reply."""
        if not self.chat_entry.get().strip():
            return
        self._handsfree_committed = ""
        self._handsfree_last_partial = ""
        self._send_chat(_from_timer=True)


    # -- Memory -------------------------------------------------------

    def _build_memory(self):
        f = self._tab("Memory")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Search:").pack(side="left")
        self.mem_query = ttk.Entry(top, width=50)
        self.mem_query.pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(top, text="Search",
                   command=self._memory_search).pack(side="left")
        # Second row (V6): the buttons did not fit on one row at
        # the default window width — the Voice notes button was
        # cut off at the right edge. Two short rows instead.
        top2 = ttk.Frame(f)
        top2.pack(fill="x", pady=(4, 0))
        ttk.Button(top2, text="List all",
                   command=self._memory_list).pack(side="left")
        ttk.Button(top2, text="People",
                   command=self._memory_people).pack(side="left", padx=4)
        ttk.Button(top2, text="Curiosities",
                   command=self._memory_curiosities).pack(side="left")
        self.mem_smart = tk.BooleanVar(value=False)
        ttk.Checkbutton(top2, text="Smart search",
                        variable=self.mem_smart).pack(side="left",
                                                      padx=4)
        ttk.Button(top2, text="Voice notes",
                   command=self._memory_notes).pack(side="left",
                                                    padx=4)
        self.mem_vector_status = ttk.Label(
            f, text="", wraplength=900, justify="left")
        self.mem_vector_status.pack(fill="x")
        self._refresh_vector_status()
        self.mem_out = tk.Text(f, wrap="word", state="disabled",
                               height=20)
        self.mem_out.pack(fill="both", expand=True, pady=6)
        cur = ttk.LabelFrame(f, text="Answer a curiosity")
        cur.pack(fill="x")
        ttk.Label(cur, text="ID:").pack(side="left")
        self.cur_id = ttk.Entry(cur, width=6)
        self.cur_id.pack(side="left", padx=4)
        self.cur_answer = ttk.Entry(cur, width=50)
        self.cur_answer.pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(cur, text="Answer",
                   command=self._curiosity_answer).pack(side="left")
        ttk.Button(cur, text="Brush off",
                   command=self._curiosity_brush_off).pack(side="left",
                                                           padx=4)
        # Document library (audit gap 1): the same operations
        # the command line has — Ask, Status, Scan, Embed, and
        # Add / Remove / List folders — in plain words. Asking
        # answers from the owner's papers only, quoting the
        # file; the doing half (Scan, Embed) is gated by the
        # ask_my_files switch, like the command line.
        lib = ttk.LabelFrame(f, text="Document library (Ask my files)")
        lib.pack(fill="x", pady=(6, 0))
        libq = ttk.Frame(lib)
        libq.pack(fill="x")
        ttk.Label(libq, text="Ask:").pack(side="left")
        self.lib_query = ttk.Entry(libq, width=50)
        self.lib_query.pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(libq, text="Ask",
                   command=self._library_ask).pack(side="left")
        ttk.Button(libq, text="Status",
                   command=self._library_status).pack(side="left",
                                                      padx=4)
        ttk.Button(libq, text="Scan",
                   command=self._library_scan).pack(side="left")
        ttk.Button(libq, text="Embed",
                   command=self._library_embed).pack(side="left",
                                                     padx=4)
        # The document graph (Stage 4 S3): walk links from a
        # name across all the files, every claim traced to its
        # passage. Needs the knowledge_graph switch ON.
        libg = ttk.Frame(lib)
        libg.pack(fill="x", pady=(4, 0))
        ttk.Label(libg, text="Know about:").pack(side="left")
        self.lib_graph_name = ttk.Entry(libg, width=50)
        self.lib_graph_name.pack(side="left", padx=4, fill="x",
                                 expand=True)
        ttk.Button(libg, text="Walk the graph",
                   command=self._library_graph_walk).pack(side="left")
        libf = ttk.Frame(lib)
        libf.pack(fill="x", pady=(4, 0))
        ttk.Label(libf, text="Folder:").pack(side="left")
        self.lib_folder = ttk.Entry(libf, width=50)
        self.lib_folder.pack(side="left", padx=4, fill="x",
                             expand=True)
        ttk.Button(libf, text="Add folder",
                   command=self._library_add).pack(side="left")
        ttk.Button(libf, text="Remove folder",
                   command=self._library_remove).pack(side="left",
                                                      padx=4)
        ttk.Button(libf, text="List folders",
                   command=self._library_list).pack(side="left")
        self.lib_status = ttk.Label(
            lib, text="", wraplength=900, justify="left")
        self.lib_status.pack(fill="x")
        self._refresh_library_status()
        ttk.Label(
            f, text="Memory never fades here: forgetting hides a row "
                    "or supersedes it — nothing is ever hard-deleted. "
                    "Search looks in live memory only; the cold "
                    "archive is searched from the command line.",
            wraplength=900, justify="left").pack(fill="x")

    def _refresh_vector_status(self):
        try:
            info = vs.status()
        except Exception:
            info = {"status": "Smart search status could not be "
                              "checked — keyword-only search still "
                              "works."}
        self.mem_vector_status.config(text=info["status"])

    def _memory_search(self):
        q = self.mem_query.get().strip()
        if not q:
            self._set_status("Write something to search for first.")
            return
        try:
            store = fm.load_memories()
            # The re-ranker, always on now (no switch — memory
            # stuff always works): loaded once for this search
            # and stopped afterwards. A missing model or a failed
            # load is a plain line and the search runs in fused
            # order — never a crash.
            reranker = None
            _rk = None
            if rkmod.rerank_enabled():
                try:
                    _rk = rkmod.load_reranker()
                    reranker = _rk.__enter__()
                except rkmod.RerankerError as e:
                    # A plain note in the status line, not the
                    # results box — the search still runs, in
                    # fused order, and its results replace the box.
                    self._set_status(str(e))
            try:
                if self.mem_smart.get():
                    cache = vs.EmbeddingCache()
                    try:
                        with vs.load_embedder() as emb:
                            result = vs.smart_retrieve(
                                store, q, top_k=5, embedder=emb,
                                cache=cache, reranker=reranker)
                    except vs.EmbedderError as e:
                        self._show_text(self.mem_out, str(e) + "\n\n"
                                        "Searching by keywords only.")
                        result = vs.smart_retrieve(
                            store, q, top_k=5, reranker=reranker,
                            people=fm.load_people())
                    hits = result["hits"]
                    self.mem_vector_status.config(text=result["status"])
                else:
                    hits = fm.retrieve(store, q, top_k=5,
                                       reranker=reranker,
                                       people=fm.load_people())
            finally:
                if _rk is not None:
                    _rk.close()
        except Exception as e:
            self._show_text(self.mem_out, "I could not search memory "
                            "(%s)." % e.__class__.__name__)
            return
        if not hits:
            self._show_text(self.mem_out, "I don't know — nothing "
                            "relevant stored.")
            return
        lines = []
        for h in hits:
            row = h["row"]
            lines.append("[%.3f] %s (%s, %s, %s)"
                         % (h["score"], row["text"],
                            row.get("valid_from", ""), row["kind"],
                            row["status"]))
        self._show_text(self.mem_out, "\n\n".join(lines))
        self._refresh_vector_status()

    def _memory_list(self):
        try:
            store = fm.load_memories()
            live = [r for r in store.get("rows", [])
                    if r.get("status") == "live"]
        except Exception as e:
            self._show_text(self.mem_out, "I could not read memory "
                            "(%s)." % e.__class__.__name__)
            return
        if not live:
            self._show_text(self.mem_out, "No live memories stored.")
            return
        self._show_text(self.mem_out, "\n".join(
            "[%s] %s (%s, %s)" % (r.get("id"), r.get("text"),
                                  r.get("kind"), r.get("valid_from", ""))
            for r in live))

    def _memory_notes(self):
        try:
            store = fm.load_memories()
            text = notesmod.format_notes(store)
        except Exception as e:
            self._show_text(self.mem_out, "I could not read the "
                            "voice notes (%s)." % e.__class__.__name__)
            return
        self._show_text(self.mem_out, text)

    def _memory_people(self):
        try:
            people = fm.load_people()
            recs = fm.list_people(people)
        except Exception as e:
            self._show_text(self.mem_out, "I could not read the "
                            "people list (%s)." % e.__class__.__name__)
            return
        if not recs:
            self._show_text(self.mem_out, "No people remembered yet.")
            return
        self._show_text(self.mem_out, "\n".join(
            "%s: %s (mentions %s)" % (r.get("name", "?"),
                                      r.get("note", ""),
                                      r.get("mentions", 0))
            for r in recs))

    def _memory_curiosities(self):
        try:
            rows = [r for r in curiosity.load_curiosities()
                    if r.get("status") == "open"]
        except Exception as e:
            self._show_text(self.mem_out, "I could not read "
                            "curiosities (%s)." % e.__class__.__name__)
            return
        if not rows:
            self._show_text(self.mem_out, "No open curiosities.")
            return
        self._show_text(self.mem_out, "\n".join(
            "%s: %s (topic: %s)" % (r["id"], curiosity.curiosity_text(r),
                                    r["topic"])
            for r in rows))

    def _curiosity_answer(self):
        try:
            cid = int(self.cur_id.get().strip())
        except ValueError:
            self._set_status("A curiosity answer needs its numeric ID "
                             "— pick one from the Curiosities list.")
            return
        answer = self.cur_answer.get().strip()
        if not answer:
            self._set_status("Write the answer first.")
            return
        if switches_info.blocked_reason():
            self._set_status(switches_info.blocked_reason())
            return
        try:
            row, _mem = curiosity.answer_curiosity(cid, answer,
                                                   source="owner")
        except OSError:
            self._set_status("I could not save that answer — it is "
                             "not stored. Nothing else was lost.")
            return
        if row is None:
            self._set_status("No curiosity with id %s." % cid)
            return
        self._set_status("Answered: %s" % curiosity.curiosity_text(row))
        self._memory_curiosities()

    def _curiosity_brush_off(self):
        try:
            cid = int(self.cur_id.get().strip())
        except ValueError:
            self._set_status("A brush-off needs the curiosity's "
                             "numeric ID.")
            return
        if switches_info.blocked_reason():
            self._set_status(switches_info.blocked_reason())
            return
        try:
            row = curiosity.brush_off(cid)
        except OSError:
            self._set_status("I could not save that brush-off — the "
                             "curiosity is still open.")
            return
        self._set_status("Dropped — I won't ask that again." if row
                         else "No curiosity with id %s." % cid)
        self._memory_curiosities()

    # -- Document library (audit gap 1) ---------------------------

    def _library_gated(self):
        """The plain reason a doing operation on the library is
        blocked right now, or None. Same gates as the command
        line: master, then the ask_my_files
        switch. Status and the folder list only report, so
        they never call this."""
        blocked = switches_info.blocked_reason()
        if blocked:
            return blocked
        if not libmod.ask_my_files_enabled():
            return ("Ask my files is OFF — turn on the "
                    "ask_my_files switch first (Switches tab). "
                    "The library never reads your files while "
                    "it is off.")
        return None

    def _refresh_library_status(self):
        try:
            info = libmod.library_status()
            text = info["status"]
        except Exception:
            text = ("The library status could not be checked — "
                    "asking still works from the chat.")
        self.lib_status.config(text=text)

    def _library_ask(self):
        q = self.lib_query.get().strip()
        if not q:
            self._set_status("Write a question about your "
                             "documents first.")
            return
        reason = self._library_gated()
        if reason:
            self._show_text(self.mem_out, reason)
            return
        try:
            result = libmod.ask(libmod.DEFAULT_DB_PATH, q)
            self._show_text(self.mem_out,
                            result["answer"] + "\n\n("
                            + result["status"] + ")")
        except Exception as e:
            self._show_text(self.mem_out,
                            "I could not check your documents "
                            "just now (%s) — nothing was "
                            "changed." % e.__class__.__name__)
        self._refresh_library_status()

    def _library_graph_walk(self):
        name = self.lib_graph_name.get().strip()
        if not name:
            self._set_status("Write a name to walk the graph "
                             "from first — a supplier, a person, "
                             "a product.")
            return
        try:
            from tools import doc_graph as dgmod
            if not dgmod.knowledge_graph_enabled():
                self._show_text(
                    self.mem_out,
                    "The document graph is OFF — turn on the "
                    "knowledge_graph switch first (Switches tab). "
                    "Nothing has been extracted while it is off.")
                return
            result = dgmod.answer_about(None, name)
            self._show_text(self.mem_out,
                            result["answer"] + "\n\n("
                            + result["status"] + ")")
        except Exception as e:
            self._show_text(self.mem_out,
                            "I could not walk the document graph "
                            "just now (%s) — nothing was "
                            "changed." % e.__class__.__name__)
        self._refresh_library_status()

    def _library_status(self):
        try:
            info = libmod.library_status()
        except Exception as e:
            self._show_text(self.mem_out,
                            "I could not check the library "
                            "status (%s)." % e.__class__.__name__)
            return
        lines = [info["status"],
                 "Library folders: %s"
                 % (", ".join(info["folders"]) or "none"),
                 "Ask my files switch: %s"
                 % ("ON" if info["switch_on"] else "OFF")]
        for f in info["file_status"]:
            if f["status"] != "indexed":
                lines.append("  not indexed: %s — %s"
                             % (f["path"], f["reason"]))
        self._show_text(self.mem_out, "\n".join(lines))
        self._refresh_library_status()

    def _library_scan(self):
        reason = self._library_gated()
        if reason:
            self._show_text(self.mem_out, reason)
            return
        try:
            report = libmod.scan_library()
        except Exception as e:
            self._show_text(self.mem_out,
                            "I could not scan the library "
                            "(%s) — nothing was changed."
                            % e.__class__.__name__)
            return
        lines = ["Indexed %d files (%d new, %d updated, %d "
                 "unchanged, %d passages)."
                 % (report["indexed"] + report["updated"],
                    report["indexed"], report["updated"],
                    report["unchanged"], report["chunks"])]
        for item in report["skipped"]:
            lines.append("  not indexed: %s — %s"
                         % (item["path"], item["reason"]))
        for folder in report["folders_missing"]:
            lines.append("  folder not present, skipped: %s"
                         % folder)
        for err in report["errors"]:
            lines.append("  %s" % err)
        self._show_text(self.mem_out, "\n".join(lines))
        self._refresh_library_status()

    def _library_embed(self):
        reason = self._library_gated()
        if reason:
            self._show_text(self.mem_out, reason)
            return
        try:
            with vs.load_embedder() as emb:
                result = libmod.embed_unembedded_chunks(
                    libmod.DEFAULT_DB_PATH, emb)
        except vs.EmbedderError as e:
            self._show_text(self.mem_out, str(e) + "\n\n"
                            "Searching by keywords only still "
                            "works.")
            return
        except Exception as e:
            self._show_text(self.mem_out,
                            "I could not embed the library "
                            "(%s) — nothing was changed."
                            % e.__class__.__name__)
            return
        self._show_text(self.mem_out, result["status"])
        self._refresh_library_status()

    def _library_add(self):
        folder = self.lib_folder.get().strip()
        if not folder:
            self._set_status("Write a folder path first.")
            return
        try:
            _ok, msg = libmod.add_folder(folder)
        except Exception as e:
            self._set_status("I could not add that folder "
                             "(%s)." % e.__class__.__name__)
            return
        self._set_status(msg)
        self._refresh_library_status()

    def _library_remove(self):
        folder = self.lib_folder.get().strip()
        if not folder:
            self._set_status("Write a folder path first.")
            return
        try:
            _ok, msg = libmod.remove_folder(folder)
        except Exception as e:
            self._set_status("I could not remove that folder "
                             "(%s)." % e.__class__.__name__)
            return
        self._set_status(msg)
        self._refresh_library_status()

    def _library_list(self):
        try:
            config = libmod.load_config()
            folders = config.get("folders", [])
        except Exception as e:
            self._show_text(self.mem_out,
                            "I could not read the library "
                            "folders (%s)." % e.__class__.__name__)
            return
        self._show_text(self.mem_out,
                        "\n".join(folders) if folders
                        else "No library folders yet — add one "
                             "below.")

    # -- Tools ----------------------------------------------------------

    def _build_tools(self):
        f = self._tab("Tools")
        inner = ttk.Notebook(f)
        inner.pack(fill="both", expand=True)
        self._build_tool_voice(inner)
        self._build_tool_sysaudio(inner)
        self._build_tool_schematic(inner)
        self._build_tool_needs(inner)
        self._build_tool_sdr(inner)
        self._build_tool_network(inner)
        self._build_tool_research(inner)
        self._build_tool_multimodel(inner)
        self._build_tool_soak(inner)
        self._build_tool_finance(inner)
        self._build_tool_desk(inner)
        self._build_tool_calendar(inner)
        self._build_tool_calculator(inner)
        self._build_tool_watch_learn(inner)

    def _tool_frame(self, notebook, title):
        frame = ttk.Frame(notebook, padding=8)
        notebook.add(frame, text=title)
        return frame

    def _tool_output(self, frame):
        out = tk.Text(frame, wrap="word", state="disabled", height=18)
        out.pack(fill="both", expand=True, pady=6)
        return out

    def _build_tool_voice(self, nb):
        f = self._tool_frame(nb, "Voice")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Status",
                   command=self._voice_status).pack(side="left")
        ttk.Button(row, text="Voice ON",
                   command=lambda: self._flip("voice", True)).pack(
                       side="left", padx=4)
        ttk.Button(row, text="Voice OFF",
                   command=lambda: self._flip("voice", False)).pack(
                       side="left")
        ttk.Button(row, text="Duplex ON",
                   command=lambda: self._flip("duplex_listening",
                                              True)).pack(side="left",
                                                          padx=4)
        ttk.Button(row, text="Duplex OFF",
                   command=lambda: self._flip("duplex_listening",
                                              False)).pack(side="left")
        ttk.Button(row, text="Listen once",
                   command=self._listen_once).pack(side="left", padx=4)
        self.voice_out = self._tool_output(f)
        ttk.Label(f, text="Voice is the Chat tab's Listen button and "
                  "spoken replies. Duplex finishes what is being said "
                  "while listening, then answers. Headphones are "
                  "recommended.", wraplength=900,
                  justify="left").pack(fill="x")
        self._voice_status()

    def _voice_status(self):
        try:
            self._show_text(self.voice_out,
                            format_voice_status(voicemod.voice_status()))
        except Exception as e:
            self._show_text(self.voice_out, "I could not check voice "
                            "status (%s)." % e.__class__.__name__)

    def _build_tool_sysaudio(self, nb):
        f = self._tool_frame(nb, "System sound")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Status",
                   command=self._sysaudio_status).pack(side="left")
        ttk.Button(row, text="ON",
                   command=lambda: self._flip("system_audio",
                                              True)).pack(side="left",
                                                          padx=4)
        ttk.Button(row, text="OFF",
                   command=lambda: self._flip("system_audio",
                                              False)).pack(side="left")
        ttk.Button(row, text="Listen once",
                   command=self._sysaudio_listen).pack(side="left",
                                                       padx=4)
        self.sysaudio_out = self._tool_output(f)
        ttk.Label(f, text="Listens to the PC's own sound and notes "
                  "what speech it hears. Windows only — on other "
                  "systems it stays off and says so. Heard speech "
                  "is saved as a heard note, never as if the owner "
                  "said it.", wraplength=900, justify="left").pack(fill="x")
        self._sysaudio_status()

    def _sysaudio_status(self):
        try:
            s = switches_info.read_switches()
            lines = ["System sound: %s"
                     % ("ON" if s.get("system_audio") else "OFF"),
                     sysaudio_mod.SYSTEM_AUDIO_EXPLANATION]
            reason = sysaudio_mod.system_audio_status(s)
            lines.append(reason if reason
                         else "Ready — the loopback tap can open.")
            self._show_text(self.sysaudio_out, "\n".join(lines))
        except Exception as e:
            self._show_text(self.sysaudio_out, "I could not check "
                            "system sound (%s)." % e.__class__.__name__)

    def _sysaudio_listen(self):
        if switches_info.blocked_reason():
            self._show_text(self.sysaudio_out,
                            switches_info.blocked_reason())
            return
        if not switches_info.read_switches().get("system_audio"):
            self._show_text(self.sysaudio_out,
                            "System sound is OFF — turn it on first.")
            return

        def _work():
            return sysaudio_mod.listen_system_once(timeout=5.0)

        def _done(ok, value):
            if not ok:
                self._show_text(self.sysaudio_out,
                                "Listening failed (%s)." % value)
                return
            heard_ok, text, why = value
            if not heard_ok:
                self._show_text(self.sysaudio_out,
                                why or "Nothing was heard in the "
                                "system sound.")
                return
            saved, msg = sysaudio_mod.record_heard(text)
            self._show_text(self.sysaudio_out,
                            "Heard: %s\n%s" % (text, msg))

        self._run_in_thread("Listening to system sound", _work, _done)

    def _build_tool_schematic(self, nb):
        f = self._tool_frame(nb, "Schematics")
        ttk.Label(f, text="Describe the circuit or object — for "
                  "example '9V battery, 330 ohm resistor and a red "
                  "LED', or 'a small wooden box 200mm x 120mm x "
                  "80mm'.").pack(anchor="w")
        self.schem_desc = ttk.Entry(f, width=80)
        self.schem_desc.pack(fill="x", pady=4)
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.schem_kind = tk.StringVar(value="schematic")
        for kind in ("schematic", "wiring", "blueprint"):
            ttk.Radiobutton(row, text=kind, variable=self.schem_kind,
                            value=kind).pack(side="left", padx=4)
        ttk.Button(row, text="Generate",
                   command=self._generate_schematic).pack(side="left",
                                                          padx=8)
        ttk.Button(row, text="Open the drawing",
                   command=self._open_last_svg).pack(side="left")
        self.schem_out = self._tool_output(f)
        ttk.Label(f, text="Writes real files under projects/ — a "
                  "KiCad schematic, an SVG drawing, a parts list and "
                  "a netlist. Open the .kicad_sch in KiCad and run "
                  "ERC before ordering parts.",
                  wraplength=900, justify="left").pack(fill="x")

    def _generate_schematic(self):
        desc = self.schem_desc.get().strip()
        if not desc:
            self._set_status("Describe the circuit or object first.")
            return
        if switches_info.blocked_reason():
            self._show_text(self.schem_out,
                            switches_info.blocked_reason())
            return
        if not switches_info.read_switches().get("tools"):
            self._show_text(self.schem_out, "Tools switch is OFF — turn it on in the Switches tab to use the tools.")
            return
        kind = self.schem_kind.get()
        fn = {"schematic": schemmod.generate_schematic,
              "wiring": schemmod.generate_wiring,
              "blueprint": schemmod.generate_blueprint}[kind]

        def _work():
            return fn(desc)

        def _done(ok, value):
            if not ok:
                self._show_text(self.schem_out, "Generation failed "
                                "(%s)." % value)
                return
            r = value
            if not r.get("ok"):
                self._show_text(self.schem_out, r.get("error",
                                                      "Generation failed."))
                return
            self._last_svg = None
            for path in r.get("files") or []:
                if path.endswith(".svg"):
                    self._last_svg = path
            lines = ["%s: %s" % (kind.title(), r.get("title")),
                     "  parts: %s" % ", ".join(r.get("components") or [])]
            lines += ["  wrote %s" % p for p in r.get("files") or []]
            lines += ["  note: %s" % n for n in r.get("notes") or []]
            self._show_text(self.schem_out, "\n".join(lines))

        self._run_in_thread("Generating", _work, _done)

    def _open_last_svg(self):
        # V26: no Images tab any more — the drawing is named in
        # chat and opened in the system viewer (drawings are
        # vector files; chat shows raster pictures inline).
        if not self._last_svg:
            self._set_status("Generate a drawing first — there is "
                             "nothing to open yet.")
            return
        self._notify_chat(
            "Wren", "Opening the drawing: %s" % self._last_svg)
        _ok, msg = open_external(self._last_svg)
        if not _ok:
            self._set_status(msg)

    def _build_tool_needs(self, nb):
        f = self._tool_frame(nb, "Needs")
        ttk.Label(f, text="Describe the job — for example 'build a "
                  "small wooden shelf'.").pack(anchor="w")
        self.needs_job = ttk.Entry(f, width=80)
        self.needs_job.pack(fill="x", pady=4)
        ttk.Button(f, text="Assess",
                   command=self._generate_needs).pack(anchor="w")
        self.needs_out = self._tool_output(f)
        ttk.Label(f, text="Writes a needs assessment under "
                  "projects/ — requirements, parts and materials, "
                  "tools, steps, time and cost. A brain is never "
                  "required for it.", wraplength=900,
                  justify="left").pack(fill="x")

    def _generate_needs(self):
        job = self.needs_job.get().strip()
        if not job:
            self._set_status("Describe the job first.")
            return
        if switches_info.blocked_reason():
            self._show_text(self.needs_out,
                            switches_info.blocked_reason())
            return
        if not switches_info.read_switches().get("tools"):
            self._show_text(self.needs_out, "Tools switch is OFF — turn it on in the Switches tab to use the tools.")
            return

        def _work():
            return needsmod.generate_needs(job)

        def _done(ok, value):
            if not ok:
                self._show_text(self.needs_out, "Assessment failed "
                                "(%s)." % value)
                return
            self._show_text(self.needs_out,
                            needsmod.render_text(value)
                            + "\n\nwrote %s" % value["files"][0])

        self._run_in_thread("Assessing", _work, _done)

    def _build_tool_finance(self, nb):
        f = self._tool_frame(nb, "Finance")
        ttk.Label(f, text="Work out a money sum — for example "
                  "'loan 20000 at 6% for 5 years', or 'budget "
                  "<path to a budget file>'.").pack(anchor="w")
        self.finance_cmd = ttk.Entry(f, width=80)
        self.finance_cmd.pack(fill="x", pady=4)
        ttk.Button(f, text="Work it out",
                   command=self._run_finance).pack(anchor="w")
        self.finance_out = self._tool_output(f)
        ttk.Label(f, text="Plain arithmetic only, offline. Every "
                  "result is an ESTIMATE from the numbers given. "
                  "No live prices, no accounts, no spending "
                  "tracking.", wraplength=900,
                  justify="left").pack(fill="x")

    def _run_finance(self):
        text = self.finance_cmd.get().strip()
        if not text:
            self._set_status("Write a sum to work out first.")
            return

        def _work():
            return financemod.format_result(
                financemod.parse_finance_command(text))

        def _done(ok, value):
            if not ok:
                self._show_text(self.finance_out, "That sum could "
                                "not be worked out (%s)." % value)
                return
            self._show_text(self.finance_out, value)

        self._run_in_thread("Working it out", _work, _done)

    def _build_tool_desk(self, nb):
        f = self._tool_frame(nb, "Business desk")
        ttk.Label(f, text="Invoices, quotes, receipts, the customer "
                  "book, open loops, and drafts — always available, "
                  "no switch. Drafts only: nothing here ever sends.",
                  wraplength=900, justify="left").pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Desk summary",
                   command=self._run_desk_summary).pack(side="left")
        ttk.Button(row, text="Overdue + open loops",
                   command=self._run_desk_overdue).pack(side="left", padx=4)
        ttk.Button(row, text="Drafts waiting",
                   command=self._run_desk_drafts).pack(side="left")
        ttk.Button(row, text="Ledger month",
                   command=self._run_ledger_month).pack(side="left",
                                                        padx=4)
        # Export one invoice as a file beside the plain-text copy
        # (Stage 4 S2): the number, a format, one tap.
        exp_row = ttk.Frame(f)
        exp_row.pack(fill="x", pady=4)
        ttk.Label(exp_row, text="Export invoice:").pack(side="left")
        self.desk_export_number = ttk.Entry(exp_row, width=14)
        self.desk_export_number.pack(side="left", padx=4)
        self.desk_export_number.insert(0, "INV-")
        self.desk_export_fmt = tk.StringVar(value="pdf")
        ttk.OptionMenu(exp_row, self.desk_export_fmt,
                       "pdf", "pdf", "docx", "xlsx").pack(side="left")
        ttk.Button(exp_row, text="Export",
                   command=self._run_desk_export).pack(side="left", padx=4)
        self.desk_out = self._tool_output(f)
        ttk.Label(f, text="Numbers, dates and totals come from code, "
                  "never from the model. Tax is an estimate only — "
                  "check with your accountant / current rules. "
                  "The ledger keeps the money books: income, "
                  "expenses, payments, credit notes, reversals — "
                  "nothing is ever deleted, a mistake is reversed.",
                  wraplength=900, justify="left").pack(fill="x")

    def _run_desk_summary(self):
        def _work():
            return deskmod.desk_summary()
        def _done(ok, value):
            self._show_text(self.desk_out, value if ok else
                            "The desk summary could not be built (%s)." % value)
        self._run_in_thread("Desk summary", _work, _done)

    def _run_ledger_month(self):
        def _work():
            from tools import ledger as ledgermod
            import datetime
            today = datetime.date.today()
            return ledgermod.format_month_summary(
                ledgermod.month_summary(today.year, today.month))
        def _done(ok, value):
            self._show_text(self.desk_out, value if ok else
                            "The ledger month could not be built (%s)."
                            % value)
        self._run_in_thread("Ledger month", _work, _done)

    def _run_desk_export(self):
        number = self.desk_export_number.get().strip()
        fmt = self.desk_export_fmt.get().strip()
        if not number or number == "INV-":
            self._show_text(self.desk_out,
                            "Write an invoice number first, "
                            "for example INV-0001.")
            return
        def _work():
            from tools import desk_export as exportmod
            ok, path = exportmod.export_record("invoice", number, fmt)
            return path if ok else "That could not be exported: %s" % path
        def _done(ok, value):
            self._show_text(self.desk_out, value if ok else
                            "That could not be exported (%s)." % value)
        self._run_in_thread("Desk export", _work, _done)

    def _run_desk_overdue(self):
        def _work():
            from tools import briefing as briefmod
            lines = briefmod.desk_briefing_lines()
            return "\n".join(lines) if lines else (
                "Nothing overdue and no open loops.")
        def _done(ok, value):
            self._show_text(self.desk_out, value if ok else
                            "That could not be read (%s)." % value)
        self._run_in_thread("Overdue + loops", _work, _done)

    def _run_desk_drafts(self):
        def _work():
            drafts = deskmod.list_drafts()
            if not drafts:
                return "No drafts waiting."
            return "\n\n".join(
                "%s — %s\n%s" % (d.get("id"), d.get("subject", ""),
                                  d.get("body", "")) for d in drafts)
        def _done(ok, value):
            self._show_text(self.desk_out, value if ok else
                            "The drafts could not be read (%s)." % value)
        self._run_in_thread("Drafts", _work, _done)

    def _build_tool_calendar(self, nb):
        f = self._tool_frame(nb, "Calendar (Radicale)")
        ttk.Label(f, text="Your own calendar + contacts — no "
                  "Google. The local calendar always works; sync "
                  "needs the radicale switch ON and the server up. "
                  "When the server cannot be reached, this shows "
                  "the last synced copy and says it is stale — "
                  "never a silent blank.",
                  wraplength=900, justify="left").pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Calendar status",
                   command=self._run_calendar_status).pack(
                       side="left")
        ttk.Button(row, text="Sync now",
                   command=self._run_calendar_sync).pack(
                       side="left", padx=4)
        ttk.Button(row, text="Upcoming",
                   command=self._run_calendar_list).pack(side="left")
        self.cal_out = self._tool_output(f)

    def _run_calendar_status(self):
        def _work():
            from tools import calendar as calmod
            store = calmod.CalendarStore(
                switches=switches_info.read_switches())
            return "%s\n%s" % (store.status()["status"],
                               store.stale_line())
        def _done(ok, value):
            self._show_text(self.cal_out, value if ok else
                            "The calendar could not be read (%s)."
                            % value)
        self._run_in_thread("Calendar status", _work, _done)

    def _run_calendar_sync(self):
        def _work():
            from tools import calendar as calmod
            store = calmod.CalendarStore(
                switches=switches_info.read_switches())
            return store.sync()["status"]
        def _done(ok, value):
            self._show_text(self.cal_out, value if ok else
                            "That sync failed (%s)." % value)
        self._run_in_thread("Calendar sync", _work, _done)

    def _run_calendar_list(self):
        def _work():
            from tools import calendar as calmod
            store = calmod.CalendarStore(
                switches=switches_info.read_switches())
            events = store.list_events()
            if not events:
                return "No events in the local calendar.\n%s" % (
                    store.stale_line())
            lines = ["- %s — %s" % (
                e.get("summary") or "(no title)",
                e.get("start") or "") for e in events]
            lines.append(store.stale_line())
            return "\n".join(lines)
        def _done(ok, value):
            self._show_text(self.cal_out, value if ok else
                            "The calendar could not be read (%s)."
                            % value)
        self._run_in_thread("Calendar list", _work, _done)

    def _build_tool_calculator(self, nb):
        f = self._tool_frame(nb, "Calculator")
        ttk.Label(f, text="Work out any sum exactly — for example "
                  "'2 + 3 * 4', 'sqrt(16)', or 'pi * 5**2'.").pack(
                      anchor="w")
        self.calc_cmd = ttk.Entry(f, width=80)
        self.calc_cmd.pack(fill="x", pady=4)
        ttk.Button(f, text="Work it out",
                   command=self._run_calculator).pack(anchor="w")
        self.calc_out = self._tool_output(f)
        ttk.Label(f, text="Real code does the maths, so the answer "
                  "is exact — 0.1 + 0.2 is 0.3. It only ever does "
                  "maths, never runs code. Ask in chat too: 'what "
                  "is 12 * 8?'", wraplength=900,
                  justify="left").pack(fill="x")

    def _run_calculator(self):
        text = self.calc_cmd.get().strip()
        if not text:
            self._set_status("Write a sum to work out first.")
            return

        def _work():
            return calcmod.format_result(
                calcmod.parse_calculator_command(text))

        def _done(ok, value):
            if not ok:
                self._show_text(self.calc_out, "That sum could "
                                "not be worked out (%s)." % value)
                return
            self._show_text(self.calc_out, value)

        self._run_in_thread("Working it out", _work, _done)

    def _build_tool_sdr(self, nb):
        f = self._tool_frame(nb, "SDR & signals")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Hardware report",
                   command=self._sdr_hardware).pack(side="left")
        ttk.Button(row, text="Analyse a capture file…",
                   command=self._sdr_analyse).pack(side="left", padx=4)
        self.sdr_out = self._tool_output(f)
        ttk.Label(f, text="Reads a recorded IQ or WAV capture, finds "
                  "its peaks, and draws the spectrum as an SVG under "
                  "projects/. No radio hardware is needed to read a "
                  "file; live capture needs a real SDR dongle.",
                  wraplength=900, justify="left").pack(fill="x")

    def _sdr_hardware(self):
        try:
            self._show_text(self.sdr_out, sdrmod.hardware_report())
        except Exception as e:
            self._show_text(self.sdr_out, "I could not check the SDR "
                            "hardware (%s)." % e.__class__.__name__)

    def _sdr_analyse(self):
        path = filedialog.askopenfilename(
            title="Choose a capture file",
            filetypes=[("IQ / WAV captures", "*.iq *.wav"),
                       ("All files", "*.*")])
        if not path:
            return
        if switches_info.blocked_reason():
            self._show_text(self.sdr_out,
                            switches_info.blocked_reason())
            return

        def _work():
            rep = sigmod.analyze_file(path)
            svg_path = None
            if rep.get("ok"):
                stem = Path(path).stem
                svg_path = str(PROJECTS_DIR
                               / ("spectrum-%s.svg" % stem))
                sigmod.spectrum_svg(rep["spectrum"], rep["peaks"],
                                    "Spectrum — %s" % Path(path).name,
                                    svg_path)
            return rep, svg_path

        def _done(ok, value):
            if not ok:
                self._show_text(self.sdr_out, "Analysis failed (%s)."
                                % value)
                return
            rep, svg_path = value
            if not rep.get("ok"):
                self._show_text(self.sdr_out, rep.get("error",
                                                      "Analysis failed."))
                return
            lines = ["File: %s" % path,
                     "Sample rate: %s Hz, %d samples"
                     % (rep.get("sample_rate"), rep.get("samples", 0)),
                     "Peaks:"]
            for p in rep.get("peaks") or []:
                lines.append("  %.1f Hz, %.1f dB"
                             % (p.get("freq_hz", 0), p.get("mag_db", 0)))
            lines.append("SNR: %s" % (rep.get("snr") or "?"))
            if svg_path:
                lines.append("Spectrum drawing: %s" % svg_path)
                self._last_svg = svg_path
            self._show_text(self.sdr_out, "\n".join(lines))

        self._run_in_thread("Analysing capture", _work, _done)

    def _build_tool_network(self, nb):
        f = self._tool_frame(nb, "Network")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Tool status",
                   command=self._net_status).pack(side="left")
        ttk.Button(row, text="Diagnose",
                   command=self._net_diagnose).pack(side="left", padx=4)
        ttk.Button(row, text="Subnet",
                   command=self._net_subnet).pack(side="left")
        ttk.Button(row, text="Explain protocol",
                   command=self._net_explain).pack(side="left", padx=4)
        ttk.Button(row, text="Read a packet file…",
                   command=self._net_pcap).pack(side="left")
        self.net_target = ttk.Entry(f, width=40)
        self.net_target.insert(0, "127.0.0.1")
        self.net_target.pack(anchor="w", pady=4)
        self.net_out = self._tool_output(f)
        ttk.Label(f, text="Target for Diagnose, network for Subnet "
                  "(e.g. 192.168.1.0/24), protocol name for Explain "
                  "(e.g. tcp). Live capture is not in this window — "
                  "it needs its own explicit confirmation and raw "
                  "sockets, so it stays a command-line job.",
                  wraplength=900, justify="left").pack(fill="x")
        self._net_status()

    def _net_status(self):
        try:
            lines = ["Network tools on this machine, right now:"]
            for k, v in netmod.tool_presence().items():
                lines.append("  %s: %s" % (k, "present"
                                           if v else "NOT INSTALLED HERE"))
            lines.append("Packet reading here is plain pcap parsing — "
                         "no capture library is needed to read a file.")
            self._show_text(self.net_out, "\n".join(lines))
        except Exception as e:
            self._show_text(self.net_out, "I could not check network "
                            "tools (%s)." % e.__class__.__name__)

    def _net_gate(self):
        if switches_info.blocked_reason():
            self._show_text(self.net_out,
                            switches_info.blocked_reason())
            return False
        if not switches_info.read_switches().get("tools"):
            self._show_text(self.net_out, "Tools switch is OFF — turn it on in the Switches tab to use the tools.")
            return False
        if not switches_info.read_switches().get("network"):
            self._show_text(self.net_out, "Network switch is OFF — "
                            "turn it on in the Switches tab first.")
            return False
        return True

    def _net_diagnose(self):
        if not self._net_gate():
            return
        target = self.net_target.get().strip() or "127.0.0.1"

        def _work():
            return netmod.format_diagnose(netmod.diagnose(target))

        def _done(ok, value):
            self._show_text(self.net_out, value if ok
                            else "Diagnosis failed (%s)." % value)

        self._run_in_thread("Diagnosing", _work, _done)

    def _net_subnet(self):
        if not self._net_gate():
            return
        cidr = self.net_target.get().strip()
        if not cidr:
            self._set_status("Write a network first, e.g. "
                             "192.168.1.0/24.")
            return
        try:
            self._show_text(self.net_out, netmod.format_subnet(
                netmod.subnet_calc(cidr)))
        except Exception as e:
            self._show_text(self.net_out, "That subnet could not be "
                            "worked out (%s)." % e)

    def _net_explain(self):
        if not self._net_gate():
            return
        name = self.net_target.get().strip()
        if not name:
            self._set_status("Write a protocol name first, e.g. tcp.")
            return
        r = netmod.explain_protocol(name)
        if r.get("ok"):
            self._show_text(self.net_out, r["text"])
        else:
            self._show_text(self.net_out, "%s — known protocols: %s"
                            % (r["error"], ", ".join(r["known"])))

    def _net_pcap(self):
        if not self._net_gate():
            return
        path = filedialog.askopenfilename(
            title="Choose a packet file",
            filetypes=[("Packet captures", "*.pcap *.pcapng"),
                       ("All files", "*.*")])
        if not path:
            return

        def _work():
            rep = netmod.analyse_pcap(path)
            return netmod.format_pcap(rep), rep.get("ok")

        def _done(ok, value):
            if not ok:
                self._show_text(self.net_out, "Packet reading failed "
                                "(%s)." % value)
                return
            text, _ok = value
            self._show_text(self.net_out, text)

        self._run_in_thread("Reading packet file", _work, _done)

    def _build_tool_research(self, nb):
        f = self._tool_frame(nb, "Research")
        ttk.Label(f, text="Search the web or fetch a page — the one "
                  "internet use here, for research only. Searching "
                  "sends the query words to the search engine; "
                  "fetching sends the page address. No private files "
                  "or memories ever leave this machine. Needs the "
                  "network switch on.").pack(anchor="w")
        self.research_query = ttk.Entry(f, width=80)
        self.research_query.pack(fill="x", pady=4)
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Search",
                   command=self._research_search).pack(side="left")
        ttk.Button(row, text="Fetch",
                   command=self._research_fetch).pack(side="left", padx=4)
        ttk.Button(row, text="Learn this",
                   command=self._research_learn).pack(side="left")
        ttk.Button(row, text="Trusted sources",
                   command=self._research_sources).pack(side="left", padx=4)
        self.research_out = self._tool_output(f)
        ttk.Label(f, text="Every result shows its source and the "
                  "date it was searched or fetched. Trusted sources "
                  "are preferred when they cover the query — a source "
                  "becomes trusted only when the owner approves that "
                  "exact source below; proposing alone never trusts "
                  "it.", wraplength=900, justify="left").pack(fill="x")
        prow = ttk.Frame(f)
        prow.pack(fill="x", pady=4)
        ttk.Label(prow, text="Propose source:").pack(side="left")
        self.research_src_name = ttk.Entry(prow, width=18)
        self.research_src_name.pack(side="left", padx=4)
        self.research_src_url = ttk.Entry(prow, width=30)
        self.research_src_url.pack(side="left", padx=4)
        self.research_src_covers = ttk.Entry(prow, width=30)
        self.research_src_covers.pack(side="left", padx=4)
        ttk.Button(prow, text="Propose",
                   command=self._research_propose).pack(side="left")
        ttk.Button(prow, text="Approve",
                   command=self._research_approve).pack(side="left",
                                                        padx=4)
        self._research_sources()

    def _research_gate(self):
        if switches_info.blocked_reason():
            self._show_text(self.research_out,
                            switches_info.blocked_reason())
            return False
        if not switches_info.read_switches().get("tools"):
            self._show_text(self.research_out, "Tools switch is OFF.")
            return False
        gate = researchmod.network_gate()
        if gate:
            self._show_text(self.research_out, gate)
            return False
        return True

    def _research_search(self):
        if not self._research_gate():
            return
        query = self.research_query.get().strip()
        if not query:
            self._set_status("Write a search query first.")
            return

        def _work():
            return researchmod.format_search(researchmod.search(query))

        def _done(ok, value):
            self._show_text(self.research_out, value if ok
                            else "The search failed (%s)." % value)

        self._run_in_thread("Searching", _work, _done)

    def _research_fetch(self):
        if not self._research_gate():
            return
        url = self.research_query.get().strip()
        if not url:
            self._set_status("Write a page address first.")
            return

        def _work():
            return researchmod.format_fetch(researchmod.fetch(url))

        def _done(ok, value):
            self._show_text(self.research_out, value if ok
                            else "The fetch failed (%s)." % value)

        self._run_in_thread("Fetching", _work, _done)

    def _research_learn(self):
        # Learn by looking it up online (2026-11-09, all builds):
        # the first result from a source the owner has APPROVED is
        # stored as a learned memory row with its source and date.
        # An unapproved source is never learned from.
        if not self._research_gate():
            return
        query = self.research_query.get().strip()
        if not query:
            self._set_status("Write what to look up first.")
            return

        def _work():
            return learnmod.learn_from_research(query)["message"]

        def _done(ok, value):
            self._show_text(self.research_out, value if ok
                            else "Learning failed (%s)." % value)

        self._run_in_thread("Learning", _work, _done)

    def _research_sources_text(self):
        rows = learnmod.list_sources()
        lines = ["Trusted sources (approved by the owner only):"]
        trusted = [r for r in rows if r.get("status") == "approved"]
        lines.append(", ".join(r.get("name", "?") for r in trusted)
                     if trusted else "  (none yet)")
        lines.append("All sources in the catalog:")
        for r in rows:
            lines.append("  %s — %s (covers: %s; %s)"
                         % (r.get("name"), r.get("url"),
                            r.get("covers"), r.get("status")))
        return "\n".join(lines)

    def _research_sources(self):
        try:
            self._show_text(self.research_out,
                            self._research_sources_text())
        except Exception as e:
            self._show_text(self.research_out, "I could not list "
                            "sources (%s)." % e.__class__.__name__)

    def _research_propose(self):
        if switches_info.blocked_reason():
            self._show_text(self.research_out,
                            switches_info.blocked_reason())
            return
        name = self.research_src_name.get().strip()
        url = self.research_src_url.get().strip()
        covers = self.research_src_covers.get().strip()
        if not name or not url or not covers:
            self._set_status("Proposing needs a name, an address, "
                             "and what the source covers.")
            return
        try:
            r = learnmod.propose_source(name, url, covers)
        except OSError:
            self._show_text(self.research_out, "I could not save "
                            "that proposal — nothing was stored.")
            return
        self._show_text(self.research_out,
                        r.get("message", "") + "\n\n"
                        + self._research_sources_text())

    def _research_approve(self):
        if switches_info.blocked_reason():
            self._show_text(self.research_out,
                            switches_info.blocked_reason())
            return
        name = self.research_src_name.get().strip()
        if not name:
            self._set_status("Write the source name to approve first.")
            return
        import datetime

        say_so = {"by": "owner",
                  "date": datetime.date.today().isoformat(),
                  "source": name}
        try:
            r = learnmod.approve_source(name, say_so=say_so)
        except OSError:
            self._show_text(self.research_out, "I could not save "
                            "that approval — nothing was approved.")
            return
        self._show_text(self.research_out,
                        r.get("message", "") + "\n\n"
                        + self._research_sources_text())

    def _build_tool_multimodel(self, nb):
        f = self._tool_frame(nb, "Multi-model")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Status",
                   command=self._multimodel_status).pack(side="left")
        ttk.Button(row, text="ON",
                   command=lambda: self._flip("multimodel",
                                              True)).pack(side="left",
                                                          padx=4)
        ttk.Button(row, text="OFF",
                   command=lambda: self._flip("multimodel",
                                              False)).pack(side="left")
        self.mm_out = self._tool_output(f)
        ttk.Label(f, text="Heavy tasks run through more than one "
                  "model; everything else stays single-model. The "
                  "mode (together or one at a time) is decided from "
                  "measured RAM and reported on every run.",
                  wraplength=900, justify="left").pack(fill="x")
        self._multimodel_status()

    def _multimodel_status(self):
        try:
            self._show_text(self.mm_out, format_multimodel_status(
                brain.multimodel_status()))
        except Exception as e:
            self._show_text(self.mm_out, "I could not check "
                            "multi-model status (%s)."
                            % e.__class__.__name__)

    def _build_tool_soak(self, nb):
        f = self._tool_frame(nb, "Soak & digest")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Status",
                   command=self._soak_status).pack(side="left")
        ttk.Button(row, text="ON",
                   command=lambda: self._flip("soak_digest",
                                              True)).pack(side="left",
                                                          padx=4)
        ttk.Button(row, text="OFF",
                   command=lambda: self._flip("soak_digest",
                                              False)).pack(side="left")
        ttk.Button(row, text="Digest now",
                   command=self._soak_digest).pack(side="left", padx=4)
        ttk.Button(row, text="Watch a file",
                   command=self._soak_watch).pack(side="left")
        self.soak_out = self._tool_output(f)
        ttk.Label(f, text="Soak-and-digest quietly soaks up turns and "
                  "watched files, then digests them into memory when "
                  "the buffer fills. Digest now runs it by hand.",
                  wraplength=900, justify="left").pack(fill="x")
        self._soak_status()

    def _soak_status(self):
        try:
            st = soakmod.status()
            lines = ["Soak-and-digest: %s"
                     % ("ON" if st["enabled"] else "OFF"),
                     soakmod.SOAK_EXPLANATION,
                     "buffer: %d/%d items, %d/%d characters%s"
                     % (st["entries"], st["max_items"], st["chars"],
                        st["max_chars"],
                        (" — FULL (%s)" % st["full_reason"])
                        if st["full"] else "")]
            if st["watched"]:
                lines += ["  watching: %s" % p for p in st["watched"]]
            else:
                lines.append("  watching no files (Watch a file to "
                             "add one).")
            self._show_text(self.soak_out, "\n".join(lines))
        except Exception as e:
            self._show_text(self.soak_out, "I could not check soak "
                            "status (%s)." % e.__class__.__name__)

    def _build_tool_watch_learn(self, nb):
        f = self._tool_frame(nb, "Watch & learn")
        ttk.Label(f, text="Name the thing, then do it once while "
                  "Wren watches.").pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="Name:").pack(side="left")
        self.watch_name = ttk.Entry(row, width=30)
        self.watch_name.pack(side="left", padx=4)
        ttk.Label(row, text="What is it for?").pack(side="left")
        self.watch_goal = ttk.Entry(row, width=40)
        self.watch_goal.pack(side="left", padx=4)
        btns = ttk.Frame(f)
        btns.pack(fill="x")
        ttk.Button(btns, text="Watch me do this",
                   command=self._watch_start).pack(side="left")
        ttk.Button(btns, text="Stop watching",
                   command=self._watch_stop).pack(side="left", padx=4)
        ttk.Button(btns, text="Replay",
                   command=self._watch_replay).pack(side="left")
        ttk.Button(btns, text="List",
                   command=self._watch_list).pack(side="left", padx=4)
        ttk.Button(btns, text="Show",
                   command=self._watch_show).pack(side="left")
        ttk.Button(btns, text="Delete",
                   command=self._watch_delete).pack(side="left", padx=4)
        # Teach-by-correction (Stage 4 S2): one line the procedure
        # must follow next time. It is shown back before every
        # replay, and a failed replay counts against it.
        corr_row = ttk.Frame(f)
        corr_row.pack(fill="x", pady=4)
        ttk.Label(corr_row, text="Correction:").pack(side="left")
        self.watch_correction = ttk.Entry(corr_row, width=60)
        self.watch_correction.pack(side="left", fill="x", expand=True,
                                   padx=4)
        ttk.Button(corr_row, text="Add correction",
                   command=self._watch_correct).pack(side="left")
        self.watch_out = self._tool_output(f)
        ttk.Label(f, text="Wren records clicks, typed text, keys "
                  "and scrolls, and the window in front — nothing "
                  "else. It does not understand what the steps "
                  "mean, and a replay breaks if the window moved. "
                  "A replay never buys, posts, sends or logs in: "
                  "it stops at such a step and asks. The Master switch "
                  "stops watching and replaying at once. Watching "
                  "live input needs pynput; replaying needs "
                  "pyautogui (both free, installed separately) — "
                  "without them, type each step in the Chat tab "
                  "instead. A recording captures everything typed, "
                  "so do not record a login.",
                  wraplength=900, justify="left").pack(fill="x")
        self._watch_status()
        # The visible indicator: refresh the WATCHING / REPLAYING
        # line twice a second while this panel exists.
        self._watch_tick()

    def _watch_tick(self):
        try:
            state = watchmod.state_text()
            if state != "Idle.":
                self._set_status(state)
            self.root.after(500, self._watch_tick)
        except Exception:
            pass

    def _watch_status(self):
        try:
            ok, msg = watchmod.recorder_available()
            ok2, msg2 = watchmod.engine_available()
            rows = watchmod.list_procedures()
            lines = ["Watch and learn: %s" % watchmod.state_text(),
                     "Watching live input: %s" % msg,
                     "Replaying: %s" % msg2,
                     "%d learned procedure(s): %s"
                     % (len(rows), ", ".join(r["name"] for r in rows)
                        or "none yet")]
            self._show_text(self.watch_out, "\n".join(lines))
        except Exception as e:
            self._show_text(self.watch_out, "I could not check "
                            "watch and learn (%s)."
                            % e.__class__.__name__)

    def _watch_start(self):
        if switches_info.blocked_reason():
            self._show_text(self.watch_out,
                            switches_info.blocked_reason())
            return
        name = self.watch_name.get().strip()
        goal = self.watch_goal.get().strip()
        session, msg = watchmod.begin_watch(
            name, goal, window_fn=watchmod.foreground_window)
        if session is None:
            self._show_text(self.watch_out, msg)
            return
        self._watch_session = session
        self._show_text(self.watch_out, msg + "\nDo it once, then "
                        "press Stop watching.")
        self._set_status(msg)
        # Live input only when pynput is here; otherwise the
        # owner types each step in the Chat tab and the chat
        # handler feeds session.note_step_text (see _send_chat).
        ok, _ = watchmod.recorder_available()
        if not ok:
            self._show_text(self.watch_out, msg + "\n pynput is "
                            "not installed, so I cannot watch live "
                            "input. Type each step in the Chat tab "
                            "— 'click 400,300', 'type hello', "
                            "'press enter' — and I will record it.")
            return
        from pynput import keyboard as _kb
        from pynput import mouse as _ms

        def _on_click(x, y, button, pressed):
            if watchmod.foreground_window() == "Wren":
                return
            session.note_event(
                {"kind": "click", "x": x, "y": y,
                 "button": str(button).split(".")[-1],
                 "pressed": pressed})

        def _on_press(key):
            if watchmod.foreground_window() == "Wren":
                return
            try:
                text = key.char
            except AttributeError:
                text = None
            session.note_event(
                {"kind": "key",
                 "key": text if text is not None else str(key),
                 "pressed": True})

        def _on_release(key):
            session.note_event(
                {"kind": "key", "key": str(key), "pressed": False})

        def _on_scroll(x, y, dx, dy):
            if watchmod.foreground_window() == "Wren":
                return
            session.note_event(
                {"kind": "scroll", "dx": dx, "dy": dy})

        self._watch_mouse = _ms.Listener(on_click=_on_click,
                                         on_scroll=_on_scroll)
        self._watch_keys = _kb.Listener(on_press=_on_press,
                                        on_release=_on_release)
        self._watch_mouse.start()
        self._watch_keys.start()

    def _watch_stop(self):
        session = getattr(self, "_watch_session", None)
        if session is None:
            self._show_text(self.watch_out,
                            "Nothing is being watched.")
            return
        for listener in (getattr(self, "_watch_mouse", None),
                         getattr(self, "_watch_keys", None)):
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
        self._watch_mouse = None
        self._watch_keys = None
        self._watch_session = None
        # Teach-me mode: a lesson open in "showing" with this
        # name takes the recorded steps instead of saving a
        # standalone procedure — the lesson is the procedure
        # being learned, step by step.
        try:
            from tools import teach_me as teachmod
            lesson = teachmod.open_lesson_named(session.name)
            if lesson is not None and lesson.get("state") == "showing":
                ok, msg = teachmod.attach_session(
                    session.name, session,
                    switches=switches_info.read_switches())
                self._show_text(self.watch_out, msg)
                self._set_status(msg)
                self._watch_status()
                return
        except Exception:
            pass
        ok, _proc, msg = watchmod.finish_watching(session)
        self._show_text(self.watch_out, msg)
        self._set_status(msg)
        self._watch_status()

    def _watch_replay(self):
        if switches_info.blocked_reason():
            self._show_text(self.watch_out,
                            switches_info.blocked_reason())
            return
        name = self.watch_name.get().strip()
        if not name:
            self._set_status("Name the procedure to replay first.")
            return

        def _work():
            return watchmod.replay_procedure(
                name, window_checker=watchmod.foreground_window)

        def _done(ok, value):
            if not ok:
                self._show_text(self.watch_out, "Replay failed (%s)."
                                % value)
                return
            self._show_text(self.watch_out,
                            watchmod.format_replay(value))

        self._run_in_thread("Replaying %s" % name, _work, _done)

    def _watch_correct(self):
        name = self.watch_name.get().strip()
        rule = self.watch_correction.get().strip()
        if not name:
            self._set_status("Name the procedure to correct first.")
            return
        if not rule:
            self._set_status("Write the correction first — one line, "
                             "what it must do next time.")
            return
        try:
            from tools import corrections as corrmod
            ok, msg = corrmod.add_correction(name, rule)
            if not ok:
                self._show_text(self.watch_out, msg)
                return
            self.watch_correction.delete(0, "end")
            self._show_text(self.watch_out, msg + "\n\n"
                            + corrmod.show_back(name))
        except Exception as e:
            self._show_text(self.watch_out,
                            "That correction could not be saved (%s)."
                            % e.__class__.__name__)

    def _watch_list(self):
        self._watch_status()

    def _watch_show(self):
        name = self.watch_name.get().strip()
        if not name:
            self._set_status("Name the procedure to show first.")
            return
        proc = watchmod.load_procedure(name)
        if proc is None:
            self._show_text(self.watch_out,
                            "There is no procedure called %r." % name)
            return
        self._show_text(self.watch_out,
                        watchmod.render_procedure(proc))

    def _watch_delete(self):
        name = self.watch_name.get().strip()
        if not name:
            self._set_status("Name the procedure to delete first.")
            return
        # Deleting is for good — ask first, like every delete.
        if not messagebox.askyesno(
                "Delete procedure",
                "Delete the learned procedure %r for good?" % name):
            return
        ok, msg = watchmod.delete_procedure(name)
        self._show_text(self.watch_out, msg)
        self._watch_status()

    def _soak_digest(self):
        if switches_info.blocked_reason():
            self._show_text(self.soak_out,
                            switches_info.blocked_reason())
            return

        def _work():
            return soakmod.digest(force=True)

        def _done(ok, value):
            if not ok:
                self._show_text(self.soak_out, "Digest failed (%s)."
                                % value)
                return
            rep = value
            if not rep.get("ok"):
                self._show_text(self.soak_out, rep.get(
                    "message", "Digest refused."))
                return
            if rep.get("deferred"):
                self._show_text(self.soak_out, rep.get(
                    "message", "The thought is still going — nothing "
                    "digested yet."))
                return
            self._show_text(self.soak_out,
                            "Digest for %s:\n  entries seen: %s, "
                            "buffer remaining: %s\n  turns: %s "
                            "relearned, %s repeated-topic\n  watched "
                            "files: %s stored\n  contradictions: %s, "
                            "curiosities noticed: %s\n  digest file: %s"
                            % (rep["date"], rep["entries_seen"],
                               rep["buffer_remaining"],
                               rep["turns_relearned"],
                               rep["turns_repeated"],
                               rep["files_stored"],
                               rep["contradictions_found"],
                               rep["curiosities_noticed"],
                               rep["digest_file"]))
            self._soak_status()

        self._run_in_thread("Digesting", _work, _done)

    def _soak_watch(self):
        path = filedialog.askopenfilename(title="Choose a file to watch")
        if not path:
            return
        if switches_info.blocked_reason():
            self._set_status(switches_info.blocked_reason())
            return
        try:
            state = soakmod.load_state()
            ok, msg = soakmod.watch_file(state, path)
            if ok:
                soakmod.save_state(state)
            self._set_status(msg)
            self._soak_status()
        except Exception as e:
            self._set_status("I could not watch that file (%s)."
                             % e.__class__.__name__)

    # -- Switches -------------------------------------------------------

    def _build_switches(self):
        f = self._tab("Switches")
        # Scrollable: the switch list is longer than the default
        # window is tall, and entries below the fold had no way to
        # be reached. Standard Canvas + Scrollbar pattern (the chat
        # log already uses a Scrollbar the same way): the switches
        # live in an inner frame inside the canvas, and the canvas
        # scrolls it. The inner frame's width follows the canvas so
        # the switch boxes still fill the tab.
        self._switches_canvas = tk.Canvas(f, highlightthickness=0)
        scroll = ttk.Scrollbar(f, orient="vertical",
                               command=self._switches_canvas.yview)
        self._switches_canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self._switches_canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(self._switches_canvas)
        self._switches_inner = inner
        self._switches_window = self._switches_canvas.create_window(
            (0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: self._switches_canvas.configure(
            scrollregion=self._switches_canvas.bbox("all")))
        self._switches_canvas.bind(
            "<Configure>",
            lambda e: self._switches_canvas.itemconfig(
                self._switches_window, width=e.width))
        # Window colour (Theme): FIRST on the Switches tab, where
        # settings live, so it is found without scrolling. A
        # colour picker, a few preset swatches (the default grey
        # among them, so it is always one tap back), and a reset.
        # A setting, not a switch: choosing a colour is the
        # control, so there is nothing to flip.
        theme_box = ttk.LabelFrame(inner, text="Window colour")
        theme_box.pack(fill="x", pady=3)
        ttk.Label(
            theme_box,
            text=("The whole window changes colour — the main "
                  "window and every tab. Pick any colour you "
                  "like; it is saved and still there next time "
                  "you open Wren."),
            wraplength=880, justify="left").pack(
                anchor="w", padx=4, pady=2)
        current_row = ttk.Frame(theme_box)
        current_row.pack(anchor="w", padx=4, pady=2)
        self._theme_swatch = tk.Label(current_row, text="    ",
                                      relief="sunken", width=4)
        self._theme_swatch.configure(bg=self._theme_color)
        self._theme_swatch._theme_keep_bg = True
        self._theme_swatch.pack(side="left", padx=(0, 6))
        self._theme_current_var = tk.StringVar(value="")
        ttk.Label(current_row,
                  textvariable=self._theme_current_var).pack(
                      side="left")
        self._theme_refresh_label()
        ttk.Button(theme_box, text="Pick a colour…",
                   command=self._theme_pick).pack(
                       anchor="w", padx=4, pady=2)
        preset_row = ttk.Frame(theme_box)
        preset_row.pack(anchor="w", padx=4, pady=2)
        for preset_name, preset_color in thememod.PRESETS:
            btn = tk.Button(
                preset_row, text=preset_name, bg=preset_color,
                fg=thememod.text_on(preset_color),
                command=lambda h=preset_color: self._theme_set(h))
            btn._theme_keep_bg = True
            btn.pack(side="left", padx=2)
        ttk.Button(theme_box, text="Reset to default",
                   command=self._theme_reset).pack(
                       anchor="w", padx=4, pady=2)
        # Text colour (Nov 14): the same shape as the window
        # colour, beside it — the chat log and the message box
        # change colour. With nothing picked the text follows
        # the window colour (black on light, white on dark).
        text_box = ttk.LabelFrame(inner, text="Text colour")
        text_box.pack(fill="x", pady=3)
        ttk.Label(
            text_box,
            text=("The chat log and the message box change colour. "
                  "Pick any colour you like; it is saved and still "
                  "there next time you open Wren. With nothing "
                  "picked, the text follows the window colour — "
                  "black on a light window, white on a dark one."),
            wraplength=880, justify="left").pack(
                anchor="w", padx=4, pady=2)
        text_current_row = ttk.Frame(text_box)
        text_current_row.pack(anchor="w", padx=4, pady=2)
        self._text_color_swatch = tk.Label(
            text_current_row, text="    ",
            relief="sunken", width=4)
        self._text_color_swatch.configure(bg=self._text_color)
        self._text_color_swatch._theme_keep_bg = True
        self._text_color_swatch.pack(side="left", padx=(0, 6))
        self._text_color_current_var = tk.StringVar(value="")
        ttk.Label(text_current_row,
                  textvariable=self._text_color_current_var).pack(
                      side="left")
        self._text_color_refresh_label()
        ttk.Button(text_box, text="Pick a text colour…",
                   command=self._text_color_pick).pack(
                       anchor="w", padx=4, pady=2)
        ttk.Button(text_box, text="Reset to default",
                   command=self._text_color_reset).pack(
                       anchor="w", padx=4, pady=2)
        # Vision mode (Nov 28, V40.2 — real-time vision):
        # Pictures (one picture at a time, what exists
        # today) or Real-time (screen AND camera,
        # continuous). A stored setting, not a switch — the
        # same shape as the window/text colour above and
        # the Original/New row: choosing is the control, so
        # there is nothing to flip. First on the tab with
        # the other settings, so it is found without
        # scrolling. The pressed button follows the stored
        # mode, refreshed in _refresh_switches.
        vision_box = ttk.LabelFrame(inner, text="Vision mode")
        vision_box.pack(fill="x", pady=3)
        ttk.Label(
            vision_box,
            text=("Pictures: Wren looks at one picture at a time, "
                  "when you ask or when it looks on its own. "
                  "Real-time: Wren watches the screen and the "
                  "camera continuously, and speaks up when "
                  "something changes or someone comes into the "
                  "room. Flipping to Real-time turns on what it "
                  "needs — look-and-talk, the camera, Screen "
                  "watch, a vision engine, the people tracker — "
                  "and flipping back to Pictures turns nothing "
                  "off. A name you tell Wren for a face is "
                  "remembered only for this session."),
            wraplength=880, justify="left").pack(
                anchor="w", padx=4, pady=2)
        vision_row = ttk.Frame(vision_box)
        vision_row.pack(anchor="w", padx=4, pady=2)
        self._vision_mode_btns = {}
        for label, value in (("Pictures", "pictures"),
                             ("Real-time", "realtime")):
            btn = ttk.Button(
                vision_row, text=label,
                command=lambda v=value: self._set_vision_mode(v))
            btn.pack(side="left", padx=2)
            self._vision_mode_btns[value] = btn
        # Stream replies (V40.10): Auto (the door decides —
        # live + short streams, deep or complex thinks fully
        # first), On (always stream), Off (never stream). A
        # stored setting, not a switch — the same shape as the
        # Vision mode row above. The pressed button follows
        # the stored mode, refreshed in _refresh_switches.
        stream_box = ttk.LabelFrame(inner, text="Stream replies")
        stream_box.pack(fill="x", pady=3)
        ttk.Label(
            stream_box,
            text=("Auto: Wren decides each time — a short question "
                  "in a live conversation streams out as it thinks, "
                  "a deep or complex question thinks fully first. "
                  "On: replies always stream. Off: replies never "
                  "stream. Streaming only changes how fast the "
                  "words come out — never what Wren decides to say."),
            wraplength=880, justify="left").pack(
                anchor="w", padx=4, pady=2)
        stream_row = ttk.Frame(stream_box)
        stream_row.pack(anchor="w", padx=4, pady=2)
        self._stream_replies_btns = {}
        for label, value in (("Auto", "auto"),
                             ("On", "on"), ("Off", "off")):
            btn = ttk.Button(
                stream_row, text=label,
                command=lambda v=value: self._set_stream_replies(v))
            btn.pack(side="left", padx=2)
            self._stream_replies_btns[value] = btn
        self._switch_vars = {}
        for info in switches_info.SWITCHES:
            box = ttk.LabelFrame(inner, text=info["label"])
            box.pack(fill="x", pady=3)
            var = tk.BooleanVar(value=False)
            self._switch_vars[info["key"]] = var
            cb = ttk.Checkbutton(
                box, text=info["label"], variable=var,
                command=lambda k=info["key"], v=var: self._flip(k, v.get()))
            cb.pack(anchor="w")
            ttk.Label(box, text=info["explanation"], wraplength=880,
                      justify="left").pack(anchor="w", padx=4, pady=2)
            if info["key"] == "watch_and_listen":
                # Headphones-with-mic note (V40.10): beside the
                # watch-together switch, in the same spot as the
                # ml_training extra labels below — the switch
                # itself lives in switches_info.py, which this
                # build does not touch.
                ttk.Label(box, text=self.WATCH_TOGETHER_HEADPHONES_NOTE,
                          wraplength=880, justify="left").pack(
                              anchor="w", padx=4, pady=2)
            if info["key"] == "ml_training":
                # The spec line (what it needs + what this
                # machine has, detected in code) and Bunny's
                # note (Nov 15 ~01:41 CST) go under this switch,
                # in that order: switch, spec line, note.
                try:
                    from tools import ml_tiering
                    ttk.Label(box, text=ml_tiering.spec_line(),
                              wraplength=880, justify="left").pack(
                                  anchor="w", padx=4, pady=2)
                    ttk.Label(box, text=ml_tiering.ML_TRAINING_NOTE,
                              wraplength=880, justify="left").pack(
                                  anchor="w", padx=4, pady=2)
                except Exception:
                    pass
        ttk.Button(inner, text="Refresh",
                   command=self._refresh_switches).pack(anchor="w",
                                                       pady=6)

    # -- Licenses -------------------------------------------------------

    def _build_licenses(self):
        """The Licenses tab (V40.7): Wren's own MIT license
        plus every third-party license for code and libraries
        bundled in the tree. The version is the first line of
        the tab, read from main.VERSION so it stays in sync
        with the build. Plain scrolling text, like the Guide
        tab — never a blank tab, never a crash."""
        f = self._tab("Licenses")
        self._licenses_tab = f
        try:
            from main import VERSION as _version
        except Exception:
            _version = None
        try:
            from gui import licenses as licenses_mod
            text = licenses_mod.licenses_text(_version)
        except Exception:
            text = ("%s\n\nThe licenses could not be loaded."
                    % (_version or "Wren"))
        widget = tk.Text(f, wrap="word", state="disabled",
                         width=1, height=1)
        widget.pack(fill="both", expand=True)
        self._licenses_text = widget
        widget.configure(state="normal")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _build_donate(self):
        """The Donate tab (V19): Donate is its own tab, last in
        the tab row — the same words as the old Switches-tab row
        (V7), now shown directly on the tab instead of behind a
        panel. No pop-up on launch, no nagging, nothing here
        asks twice: the copy button copies the handle, and the
        label says so in plain words."""
        f = self._tab("Donate")
        self._donate_tab = f
        ttk.Label(f, text=donate_mod.HEADING,
                  wraplength=880, justify="left").pack(
                      anchor="w", pady=2)
        ttk.Label(f, text=donate_mod.DETAIL,
                  wraplength=880, justify="left").pack(
                      anchor="w", pady=2)
        ttk.Label(f, text=donate_mod.HANDLE,
                  wraplength=880, justify="left").pack(
                      anchor="w", pady=2)
        ttk.Label(f, text=donate_mod.ROW_EXPLANATION,
                  wraplength=880, justify="left").pack(
                      anchor="w", pady=2)
        confirm_var = tk.StringVar(value="")
        # Contact (V19): where to reach the developer about
        # problems with Wren — the address is a link; tapping
        # it opens it in the browser. A failed open says so
        # plainly and names the address to copy by hand.
        contact_row = ttk.Frame(f)
        contact_row.pack(anchor="w", pady=2)
        ttk.Label(contact_row,
                  text="For issues, contact the developer on "
                       "Facebook at ").pack(side="left")

        def _open_contact():
            try:
                import webbrowser
                webbrowser.open(donate_mod.CONTACT_URL)
            except Exception:
                confirm_var.set(
                    "I could not open that link — the address is "
                    "%s, to copy by hand." % donate_mod.CONTACT_URL)

        contact_link = ttk.Label(
            contact_row, text=donate_mod.CONTACT_URL,
            foreground="blue", cursor="hand2")
        try:
            contact_link.configure(font=("", 9, "underline"))
        except Exception:
            pass
        contact_link.bind("<Button-1>",
                          lambda _e: _open_contact())
        contact_link.pack(side="left")
        self.donate_contact_link = contact_link
        # GitHub (V40.9): Wren's home on GitHub — the same kind
        # of clickable link as the contact link above; tapping
        # it opens it in the browser. A failed open says so
        # plainly and names the address to copy by hand.
        github_row = ttk.Frame(f)
        github_row.pack(anchor="w", pady=2)
        ttk.Label(github_row,
                  text="Wren on GitHub: ").pack(side="left")

        def _open_github():
            try:
                import webbrowser
                webbrowser.open(donate_mod.GITHUB_URL)
            except Exception:
                confirm_var.set(
                    "I could not open that link — the address is "
                    "%s, to copy by hand." % donate_mod.GITHUB_URL)

        github_link = ttk.Label(
            github_row, text=donate_mod.GITHUB_URL,
            foreground="blue", cursor="hand2")
        try:
            github_link.configure(font=("", 9, "underline"))
        except Exception:
            pass
        github_link.bind("<Button-1>",
                         lambda _e: _open_github())
        github_link.pack(side="left")
        self.donate_github_link = github_link
        confirm_label = ttk.Label(f, textvariable=confirm_var,
                                  wraplength=880, justify="left")
        confirm_label.pack(anchor="w", pady=2)
        self.donate_confirm_label = confirm_label

        def _on_copy():
            ok, message = donate_mod.copy_handle(self.root)
            confirm_var.set(message)
            self.donate_copy_ok = ok

        self.donate_copy_button = ttk.Button(
            f, text=donate_mod.COPY_BUTTON_TEXT,
            command=_on_copy)
        self.donate_copy_button.pack(anchor="w", pady=4)
        self.donate_copy_ok = None

    def _refresh_switches(self):
        try:
            current = switches_info.read_switches()
        except Exception:
            return
        for key, var in self._switch_vars.items():
            var.set(bool(current.get(key, False)))
        # The Vision mode row's pressed states follow the
        # stored mode, the same as the Original/New row.
        self._refresh_vision_mode_row()
        # The Stream replies row's pressed states follow the
        # stored mode the same way.
        self._refresh_stream_replies_row()
        # The Chat-tab Speak button follows the same switch, so
        # it stays in step when the switch changes on the
        # Switches tab too (V36).
        self._set_speak_btn()

    def _flip(self, key, value):
        if key == "avatar" and value and not self._avatar_available:
            # Pillow is missing: refuse plainly, like any other
            # switch whose backing cannot run here.
            if key in self._switch_vars:
                self._switch_vars[key].set(False)
            msg = ("The avatar needs Pillow, an image library that "
                   "is not installed here — the avatar stays OFF.")
            messagebox.showinfo("Switch did not change", msg)
            self._set_status(msg)
            return
        ok, msg = switches_info.set_switch(key, value)
        if not ok:
            # Put the checkbox back: the switch did not change.
            if key in self._switch_vars:
                self._switch_vars[key].set(not value)
            messagebox.showinfo("Switch did not change", msg)
            self._set_status(msg)
        else:
            label = next((s["label"] for s in switches_info.SWITCHES
                          if s["key"] == key), key)
            # The bundling announcement already names the flipped
            # switch and its state — it IS the status line when
            # anything cascaded; otherwise the plain line.
            self._set_status(msg if msg else "%s is now %s."
                             % (label, "ON" if value else "OFF"))
            if key == "avatar":
                # Keep the stored size in sync with the switch, so
                # the two can never disagree: ON from Off lands on
                # Half, OFF stores "off".
                current_size = self._avatar_size()
                if value and current_size == "off":
                    switches_info.set_avatar_size("half")
                elif not value:
                    switches_info.set_avatar_size("off")
            if key in ("avatar", "avatar_motion"):
                # Re-lay out so the panel gets the new state at
                # once. Motion used to be missed here: flipping
                # it on the Switches tab wrote the switch but
                # never pushed it to the panel until some other
                # relayout happened.
                self._apply_avatar_layout()
            if key == "voice_session" and not value:
                # The switch going off ends the session at once:
                # the voices are forgotten, not kept for later.
                self._end_voice_session()
            if key in ("vision_vlm", "vision_builtin"):
                # The vision engine changed while real-time is
                # live: the held seer follows the engine at
                # once, and the status line says which engine
                # describes now.
                self._vision_server_sync()
                self._set_vision_status()
            # A gate switch flipped — or a cascade flipped one
            # with it (App control bringing Automation on, for
            # example): the daemon starts with the program when
            # the gates hold, and stops when they fail — re-checked
            # here, not only at launch. The remote endpoint
            # (Stage 5 S5) is re-checked the same way. Both are
            # idempotent re-checks: a flip that touches no gate
            # is a no-op here.
            self._maybe_start_daemon()
            self._maybe_start_remote()
        self._refresh_switches()

    # -- Models -----------------------------------------------------------
    # Performance note (V40.10, Bunny's order): the same words as
    # the GitHub README — Wren is designed to run in real time on
    # a very powerful PC; on a super fast system that is basically
    # instant; on a lower-spec PC it still works, it just takes
    # time. (V40.9 had a shorter paraphrase; Bunny's Dec 7
    # framing is the full README wording.)
    MODELS_PERFORMANCE_NOTE = (
        "Wren is designed to run in real time on a very powerful "
        "PC — a strong CPU, plenty of RAM, and ideally a good "
        "graphics card — so it can watch the screen, think about "
        "what it sees, listen to you, and respond, all at the "
        "same time. On a super fast system that is basically "
        "instant. On a lower-spec PC it still works, it just "
        "takes time: replies come slower, and that is most "
        "noticeable with vision turned on, since watching the "
        "screen or camera adds a lot of work. If Wren feels "
        "slow, try a smaller model, or switch vision to "
        "picture-at-a-time instead of real-time.")

    # Headphones-with-mic note (V40.10): beside the
    # watch-together switch. Headphones with a mic are the
    # design target for watching together — without them the
    # PC's sound comes out of the speakers and back into the
    # mic. A mic alone still works fine for just talking.
    WATCH_TOGETHER_HEADPHONES_NOTE = (
        "Use headphones with a mic for this: with headphones on, "
        "the PC's sound and your voice stay separate and clear. "
        "Without headphones, the PC's sound comes out of the "
        "speakers and back into the mic, so it all gets muddled. "
        "A mic alone still works fine for just talking to Wren.")

    def _build_models(self):
        f = self._tab("Models")
        # Scrollable (Stage 2 S0): the tab is 1275 px tall in a
        # 980x720 window, and the slot buttons + thinker picker
        # below the fold were never mapped — unreachable by Tab,
        # mouse or sight. Same Canvas + Scrollbar pattern as the
        # Switches tab: the content lives in an inner frame inside
        # the canvas, and the canvas scrolls it. The inner frame's
        # width follows the canvas so the rows still fill the tab.
        self._models_canvas = tk.Canvas(f, highlightthickness=0)
        scroll = ttk.Scrollbar(f, orient="vertical",
                               command=self._models_canvas.yview)
        self._models_canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self._models_canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(self._models_canvas)
        self._models_inner = inner
        self._models_window = self._models_canvas.create_window(
            (0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: self._models_canvas.configure(
            scrollregion=self._models_canvas.bbox("all")))
        self._models_canvas.bind(
            "<Configure>",
            lambda e: self._models_canvas.itemconfig(
                self._models_window, width=e.width))
        f = inner
        ttk.Button(f, text="Refresh",
                   command=self._models_refresh).pack(anchor="w")
        # Performance note (V40.10): real-time needs a very
        # powerful PC, instant on a super fast system, slower on
        # a lower-spec one — at the top of the tab, where someone
        # picking a brain will see it before choosing a model size.
        ttk.Label(f, text=self.MODELS_PERFORMANCE_NOTE,
                  wraplength=900, justify="left").pack(
                      anchor="w", pady=(6, 0))
        self.models_out = tk.Text(f, wrap="word", state="disabled",
                                  height=30)
        self.models_out.pack(fill="both", expand=True, pady=6)
        # -- Model slots tree (V5): the labelled tree, kept below
        # the existing brain + multi-model text, which stays
        # exactly as it was. --
        ttk.Label(f, text="Model slots — one slot per job:").pack(
            anchor="w")
        self.slots_tree = ttk.Treeview(
            f, columns=("slot", "model", "status", "ram"),
            show="headings", height=8)
        self.slots_tree.heading("slot", text="Slot")
        self.slots_tree.heading("model", text="Model")
        self.slots_tree.heading("status", text="Status")
        self.slots_tree.heading("ram", text="RAM")
        self.slots_tree.column("slot", width=130)
        self.slots_tree.column("model", width=380)
        self.slots_tree.column("status", width=170)
        self.slots_tree.column("ram", width=110)
        self.slots_tree.pack(fill="x", pady=2)
        slot_btns = ttk.Frame(f)
        slot_btns.pack(fill="x")
        ttk.Button(slot_btns, text="Load selected slot",
                   command=lambda: self._slots_load_release(
                       "load")).pack(side="left")
        ttk.Button(slot_btns, text="Release selected slot",
                   command=lambda: self._slots_load_release(
                       "release")).pack(side="left", padx=4)
        self.slots_ram_label = ttk.Label(
            f, text="Checking slots…", wraplength=900, justify="left")
        self.slots_ram_label.pack(fill="x", pady=2)
        self.slots_legend = ttk.Label(
            f, text="Checking slots…", wraplength=900, justify="left")
        self.slots_legend.pack(fill="x", pady=2)
        ttk.Label(f, text="One model runs by default. Two run at "
                  "once only where the pair fits — the two-model "
                  "switch (Switches tab) refuses a pair that does "
                  "not fit in measured RAM, and the thinker then "
                  "uses the main model.", wraplength=900,
                  justify="left").pack(fill="x")
        ttk.Label(f, text="Models are local GGUF files in models/. "
                  "A missing file is a fallback, not a lie — a slot "
                  "with no model says so plainly and generation is "
                  "not offered as if it worked.", wraplength=900,
                  justify="left").pack(fill="x")
        # -- Two-model thinker pick (V15 follow-up): the owner
        # picks which model the background thinker runs on. The
        # pick is the thinker_model setting; empty means the
        # smallest other loaded model. The RAM gate in
        # tools/two_model.py still decides whether both fit. --
        ttk.Label(f, text="Second model for background thinking "
                  "(two-model):").pack(anchor="w", pady=(8, 0))
        thinker_row = ttk.Frame(f)
        thinker_row.pack(fill="x")
        self.thinker_var = tk.StringVar(value="")
        self.thinker_box = ttk.Combobox(
            thinker_row, textvariable=self.thinker_var, width=60)
        self.thinker_box.pack(side="left")
        ttk.Button(thinker_row, text="Set thinker model",
                   command=self._thinker_set).pack(side="left", padx=4)
        ttk.Button(thinker_row, text="Auto",
                   command=self._thinker_auto).pack(side="left")
        self.thinker_label = ttk.Label(
            f, text="Thinker model: auto (the smallest other loaded "
            "model).", wraplength=900, justify="left")
        self.thinker_label.pack(fill="x")
        self._thinker_refresh()
        # -- Model slot picker (V19): one dropdown per GGUF slot
        # plus three parallel brain slots. A pick is stored at
        # once (no Set button — it is a picker, not a form);
        # "auto" means the usual fallback chain. A pick the
        # recorded runner cannot run is refused plainly and the
        # dropdown goes back to the stored pick. The Music and
        # Picture slots have dropdowns too (MusicGen variants /
        # picture models — not GGUF files), and a pick this PC
        # cannot run is refused plainly instead of offered.
        # Signal holds no model, so it has no dropdown — the
        # label below says so instead of pretending. --
        ttk.Label(f, text="Pick the model for each slot:").pack(
            anchor="w", pady=(8, 0))
        self._picker_vars = {}
        self._picker_boxes = {}
        for spec in pickmod.PICKER_ROWS:
            row = ttk.Frame(f)
            row.pack(fill="x")
            ttk.Label(row, text=spec["label"] + ":",
                      width=22).pack(side="left")
            var = tk.StringVar(value="auto")
            box = ttk.Combobox(row, textvariable=var, width=60,
                               state="readonly")
            box.pack(side="left")
            box.bind("<<ComboboxSelected>>",
                     lambda _e, key=spec["key"]:
                     self._picker_changed(key))
            # Browse… (V19): a model from anywhere on the PC,
            # not just the models folder — a .gguf file for a
            # brain slot, a model folder for Music / Picture.
            ttk.Button(row, text="Browse…",
                       command=lambda key=spec["key"]:
                       self._picker_browse(key)).pack(side="left",
                                                      padx=4)
            self._picker_vars[spec["key"]] = var
            self._picker_boxes[spec["key"]] = box
        self.picker_label = ttk.Label(
            f, text="Model picks: auto — the usual fallback chain.",
            wraplength=900, justify="left")
        self.picker_label.pack(fill="x")
        self.brains_label = ttk.Label(
            f, text="Brains: checking…", wraplength=900,
            justify="left")
        self.brains_label.pack(fill="x")
        ttk.Label(f, text="Music and Picture have their own dropdowns "
                  "above: MusicGen-small / medium / large for tunes, "
                  "SD 1.5 / SD Turbo / SDXL Turbo / SDXL base for "
                  "pictures. A bigger model needs a stronger PC — on "
                  "a PC that cannot run it the pick is refused "
                  "plainly, never offered as a choice that cannot "
                  "run. Signal holds no model, so it has no pick. "
                  "The background thinker's pick is above (\"Second "
                  "model for background thinking\"). Three brains "
                  "running at once is not built yet — the picker "
                  "records the picks and says whether they would "
                  "fit together, and until then they run one at a "
                  "time. Browse… picks a model from anywhere on the "
                  "PC instead of the models folder. The pick is "
                  "saved and loaded back automatically when Wren "
                  "starts, so you never re-pick it — a model cannot "
                  "stay in memory while Wren is closed, so what "
                  "survives is the pick, and startup loads it back.",
                  wraplength=900, justify="left").pack(
            fill="x")
        self.media_gate_label = ttk.Label(
            f, text="", wraplength=900, justify="left")
        self.media_gate_label.pack(fill="x")
        self._picker_refresh()
        self._models_refresh()

    def _thinker_refresh(self):
        """Fill the thinker-model dropdown and label from disk +
        the stored pick. Never crashes the tab: a bad read
        leaves the old rows and says so in the label."""
        try:
            self.thinker_box["values"] = \
                twomod.list_thinker_candidates()
            current = (switches_info.read_switches().get(
                "thinker_model") or "").strip()
            self.thinker_var.set(current)
            self.thinker_label.configure(text=(
                "Thinker model: %s." % (
                    current or "auto — the smallest other loaded "
                    "model")))
        except Exception as e:
            self.thinker_label.configure(text=(
                "I could not list the thinker models (%s)."
                % e.__class__.__name__))

    def _thinker_set(self):
        """Save the dropdown's pick as the thinker model. A name
        that is not on disk is refused plainly and nothing
        changes."""
        try:
            result = twomod.set_thinker_model(self.thinker_var.get())
        except Exception as e:
            self._set_status("I could not save the thinker model "
                             "(%s)." % e.__class__.__name__)
            return
        if not result.get("ok"):
            self._set_status(result.get(
                "error", "I could not save that pick."))
            return
        picked = result.get("thinker_model") or ""
        self.thinker_var.set(picked)
        self.thinker_label.configure(text=(
            "Thinker model: %s." % (
                picked or "auto — the smallest other loaded model")))
        self._set_status("Thinker model set to %s."
                         % (picked or "auto"))

    def _thinker_auto(self):
        """Clear the pick: the smallest other loaded model is
        used instead."""
        self.thinker_var.set("")
        self._thinker_set()

    def _picker_refresh(self):
        """Fill the slot-picker dropdowns and labels from disk +
        the stored picks. Never crashes the tab: a bad read
        leaves the old rows and says so in the label."""
        try:
            choices = pickmod.list_choices()
            for key, box in self._picker_boxes.items():
                if key in pickmod.MEDIA_SLOTS:
                    values = pickmod.list_media_choices(key)
                else:
                    values = choices
                box["values"] = values
                stored = pickmod.get_pick(key) or "auto"
                if pickmod.is_path_pick(stored):
                    # A browsed pick lives outside models/: the
                    # dropdown shows its name (the full path is
                    # in the status line below), and the name
                    # goes first in the values so the readonly
                    # box can hold it.
                    shown = pickmod.display_pick(stored)
                    if shown not in values:
                        values = [shown] + list(values)
                        box["values"] = values
                    stored = shown
                elif stored not in values:
                    stored = "auto"
                self._picker_vars[key].set(stored)
            details = []
            for spec in pickmod.PICKER_ROWS:
                st = pickmod.pick_status(spec["key"])
                details.append("%s: %s" % (spec["label"],
                                           st["detail"]))
            self.picker_label.configure(text=" ".join(details))
            notes = []
            for k in pickmod.MEDIA_SLOTS:
                note = pickmod.media_gate_note(k)
                # Music and Picture often carry the same RAM
                # advice — show it once, not twice.
                if note and note not in notes:
                    notes.append(note)
            self.media_gate_label.configure(text=" ".join(notes))
            brains = pickmod.brains_status()
            self.brains_label.configure(text=(
                "Brains: %s (%s)."
                % (brains["mode"], brains["reason"])))
        except Exception as e:
            self.picker_label.configure(text=(
                "I could not list the model picks (%s)."
                % e.__class__.__name__))

    def _picker_changed(self, key):
        """Save one dropdown's pick at once. A refused pick
        (not on disk, or Vision on a GPT4All install) puts the
        dropdown back to the stored pick and says so plainly;
        a saved pick refreshes the slots tree, so the tree
        shows what the pick routes to."""
        try:
            result = pickmod.set_pick(
                key, self._picker_vars[key].get())
        except Exception as e:
            self._set_status("I could not save that pick (%s)."
                             % e.__class__.__name__)
            self._picker_refresh()
            return
        if not result.get("ok"):
            self._set_status(result.get(
                "error", "I could not save that pick."))
            self._picker_refresh()
            return
        picked = result.get("pick") or "auto"
        label = next((r["label"] for r in pickmod.PICKER_ROWS
                      if r["key"] == key), key)
        if key == "music":
            # A new music pick only takes effect on the next load:
            # drop the loaded pipeline (if any) so the next tune
            # uses the pick, not the old model.
            try:
                from tools import music_gen
                music_gen.reset_music_runner()
            except Exception:
                pass
        elif key == "picture":
            try:
                from tools import image_gen
                image_gen.reset_image_runner()
            except Exception:
                pass
        self._picker_refresh()
        self._models_refresh()
        self._set_status("%s set to %s." % (label, picked))

    def _picker_browse(self, key):
        """Pick a model from anywhere on the PC (Browse…): a
        .gguf file for a brain slot, a model folder for Music /
        Picture — and, for Picture, a single-file checkpoint
        (.safetensors/.ckpt) too (V33). The file dialog offers
        both: pick the checkpoint file itself, or pick a model
        folder by its model_index.json. The full path is stored,
        so it survives a restart and loads back at startup. A
        cancelled dialog changes nothing; a refused pick says so
        plainly and the dropdown goes back to the stored pick.
        The save goes through _picker_changed, so a browse
        behaves exactly like a dropdown pick."""
        try:
            label = next((r["label"] for r in pickmod.PICKER_ROWS
                          if r["key"] == key), key)
            if key == "picture":
                picked = filedialog.askopenfilename(
                    title=("Pick a picture model: a single file "
                           "(.safetensors/.ckpt), or a model "
                           "folder's model_index.json"),
                    filetypes=[("Single-file picture models",
                                "*.safetensors *.ckpt"),
                               ("Picture model folder",
                                "model_index.json"),
                               ("All files", "*.*")])
                if picked and Path(picked).name == "model_index.json":
                    # A folder picked by its index: store the
                    # folder, not the file inside it.
                    picked = str(Path(picked).parent)
            elif key in pickmod.MEDIA_SLOTS:
                picked = filedialog.askdirectory(
                    title="Pick the %s model folder" % label)
            else:
                picked = filedialog.askopenfilename(
                    title="Pick a GGUF model file for %s" % label,
                    filetypes=[("GGUF models", "*.gguf"),
                               ("All files", "*.*")])
            if not picked:
                return
            self._picker_vars[key].set(picked)
            self._picker_changed(key)
        except Exception as e:
            self._set_status("I could not save that pick (%s)."
                             % e.__class__.__name__)
            self._picker_refresh()

    def _startup_load_models(self):
        """Load the stored model picks back at startup (see
        tools/model_picker.startup_load). Runs in a worker
        thread; the report lands in chat and the status line
        from the main thread. Never raises, never blocks
        startup — a load that fails is a plain note. A window
        closed in the first second means the timer's root is
        already gone: that is a quiet return, not a crash."""
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        self._run_in_thread(
            "Loading your models",
            lambda: pickmod.startup_load(),
            self._startup_load_done)

    def _startup_dependency_check(self):
        """Check what Wren needs to run, once, at startup (see
        tools/dependency_check). Runs in a worker thread; the
        report lands in chat and the status line from the main
        thread — and only when something is missing, so a
        healthy start says nothing at all. Never raises, never
        blocks startup. A window closed in the first seconds
        means the timer's root is already gone: that is a quiet
        return, not a crash."""
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        try:
            from tools import dependency_check as _dc
        except Exception:
            return

        def _run():
            try:
                report = _dc.check(BASE)
                _dc.write_status(BASE, report)
            except Exception as exc:
                report = {"ok": True, "missing": [], "notes": [],
                          "checks": [], "error": str(exc)}
            # Hardware swap (tools/hardware.py): the once-per-
            # start fingerprint — instant, never raises. Its
            # message joins the notes, so the owner is told
            # plainly when the chip or the graphics card
            # changed, and hears nothing at all on a healthy
            # start. check_startup returns a dict; only its
            # "message" is shown, and only when it is non-empty.
            try:
                from tools import hardware as _hw
                _hw_result = _hw.check_startup(BASE)
                _hw_message = (_hw_result.get("message")
                               if isinstance(_hw_result, dict) else "")
                if _hw_message:
                    report.setdefault("notes", []).append(_hw_message)
            except Exception:
                pass
            return report

        self._run_in_thread("Checking dependencies", _run,
                            self._startup_dependency_done)

    def _startup_dependency_done(self, ok, value):
        """Report the startup dependency check: nothing when
        all is well; the missing pieces in plain words when
        something required is absent, plus the optional notes
        (a voice or a model that is not there yet — Wren still
        works without them). (V40.1, Nov 24, 2026: a runner
        warning is dropped when a brain server is already
        known live — the check can name the wrong binary
        while the brain loads on the real one — and the load
        report corrects a warning already posted.)"""
        try:
            if not ok:
                return
            report = value if isinstance(value, dict) else {}
            missing = report.get("missing") or []
            notes = report.get("notes") or []
            checks = report.get("checks") or []
            if getattr(self, "_brain_server_live", False):
                runner_detail = None
                for c in checks:
                    if isinstance(c, dict) \
                            and c.get("name") == "runner":
                        runner_detail = c.get("detail")
                        break
                if runner_detail:
                    missing = [m for m in missing
                               if m != runner_detail]
            if not missing and not notes:
                return
            parts = []
            if missing:
                parts.append("Something Wren needs is missing: "
                             + " ".join(missing))
                for c in checks:
                    if isinstance(c, dict) \
                            and c.get("name") == "runner" \
                            and c.get("ok") is not True \
                            and c.get("detail") in missing:
                        self._runner_warning_posted = True
                        break
            if notes:
                parts.append("Also: " + " ".join(notes))
            text = " ".join(parts)
            self._notify_chat("Wren", text)
            self._set_status(text)
        except Exception:
            return

    def _startup_load_done(self, ok, value):
        """Report the startup load: what loaded, what waits,
        and any plain notes (a pick whose file moved, a load
        that failed). Nothing loaded is not an error — a fresh
        install has no picks, and then nothing is said at
        all."""
        try:
            if not ok:
                self._set_status(
                    "I could not load your saved models at startup "
                    "(%s) — nothing is loaded yet." % value)
                return
            report = value if isinstance(value, dict) else {}
            loaded = report.get("loaded") or []
            waiting = report.get("waiting") or []
            notes = report.get("notes") or []
            if not loaded and not waiting and not notes:
                return
            parts = []
            for entry in loaded:
                parts.append("%s loaded (%s)."
                             % (entry.get("label", "A model"),
                                entry.get("detail", "ready")))
            for entry in waiting:
                parts.append("%s waits: %s"
                             % (entry.get("label", "A model"),
                                entry.get("reason", "")))
            for note in notes:
                parts.append(note)
            # A brain that loaded on a server proves the runner
            # works, whatever the dependency check said (V40.1,
            # Nov 24, 2026): remember it, and correct a runner
            # warning already shown.
            server_live = False
            for entry in loaded:
                if "server running on port" in str(
                        entry.get("detail", "")):
                    server_live = True
                    break
            if server_live:
                self._brain_server_live = True
                if getattr(self, "_runner_warning_posted", False):
                    parts.append("The runner is fine after all — "
                                 "the brain loaded on it.")
                    self._runner_warning_posted = False
            text = " ".join(parts)
            self._notify_chat("Wren", text)
            self._set_status(text)
            try:
                self._picker_refresh()
                self._models_refresh()
            except Exception:
                pass
        except Exception:
            pass

    def _slots_refresh_tree(self, summary):
        """Fill the slots tree and the RAM-honest line from a
        slots summary. Never crashes the tab: a bad summary
        leaves the old rows and says so in the status line."""
        try:
            for item in self.slots_tree.get_children():
                self.slots_tree.delete(item)
            for row in summary.get("slots") or []:
                self.slots_tree.insert(
                    "", "end", iid=row["key"],
                    values=slots_tree_values(row))
            self.slots_ram_label.configure(
                text=format_slots_ram_line(summary))
            self.slots_legend.configure(
                text=format_slots_legend(summary))
        except Exception as e:
            self._set_status("I could not show the model slots "
                             "(%s)." % e.__class__.__name__)

    def _slots_selected_key(self):
        sel = self.slots_tree.selection()
        return sel[0] if sel else None

    def _slots_load_release(self, action):
        """Load / release the selected slot, in a thread (a GGUF
        load starts a real server and can take a while), then
        refresh the tree. Blocked (master off)
        says so plainly and changes nothing."""
        key = self._slots_selected_key()
        if not key:
            self._set_status("Pick a slot in the tree first.")
            return
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return

        def _work():
            if action == "load":
                return slotsmod.load_slot(key)
            return slotsmod.release_slot(key)

        def _done(ok, value):
            if not ok:
                self._set_status("That slot could not be %s (%s)."
                                 % ("loaded" if action == "load"
                                    else "released", value))
                return
            _ok, detail = value
            self._set_status(detail)
            self._models_refresh()

        self._run_in_thread(
            "Loading slot" if action == "load" else "Releasing slot",
            _work, _done)

    def _models_refresh(self):
        def _work():
            try:
                # V40.2 (Dec 1, picture fixes): the one-line
                # picture health check — which step is missing,
                # in plain words. Never breaks the refresh.
                from tools import image_gen as _ig
                _pic = _ig.picture_health_line()
            except Exception:
                _pic = ""
            return {"brain": (format_brain_status(brain.status())
                              + "\n\n"
                              + format_multimodel_status(
                                  brain.multimodel_status())),
                    "slots": slotsmod.slots_summary(),
                    "pictures": _pic}

        def _done(ok, value):
            if not ok:
                self._show_text(self.models_out,
                                "I could not check model status (%s)."
                                % value)
                return
            _text = value["brain"]
            if value.get("pictures"):
                _text += "\n\n" + value["pictures"]
            self._show_text(self.models_out, _text)
            self._slots_refresh_tree(value["slots"])
            self._picker_refresh()

        self._run_in_thread("Checking models", _work, _done)

    # -- Projects ---------------------------------------------------------

    def _build_projects(self):
        f = self._tab("Projects")
        left = ttk.Frame(f)
        left.pack(side="left", fill="y", padx=(0, 8))
        ttk.Label(left, text="Projects").pack(anchor="w")
        self.project_list = tk.Listbox(left, width=34, height=12)
        self.project_list.pack(fill="y")
        self.project_list.bind("<<ListboxSelect>>",
                               lambda _e: self._project_selected())
        ttk.Label(left, text="Files in project").pack(anchor="w",
                                                      pady=(8, 0))
        self.file_list = tk.Listbox(left, width=34, height=12)
        self.file_list.pack(fill="y")
        self.file_list.bind("<<ListboxSelect>>",
                            lambda _e: self._file_selected())
        ttk.Button(left, text="Refresh",
                   command=self._refresh_projects).pack(anchor="w",
                                                        pady=4)
        # Scrollable right side (V6): the deadlines and backups
        # panels sit below the fold at the default window size.
        # The project list on the left stays fixed; only the
        # right side scrolls.
        right_outer = ttk.Frame(f)
        right_outer.pack(side="right", fill="both", expand=True)
        _pcanvas = tk.Canvas(right_outer)
        # The drawing canvas keeps its own colour: the theme
        # walk leaves it alone.
        _pcanvas._theme_keep_bg = True
        _pscroll = ttk.Scrollbar(right_outer, orient="vertical",
                                 command=_pcanvas.yview)
        _pcanvas.configure(yscrollcommand=_pscroll.set)
        _pscroll.pack(side="right", fill="y")
        _pcanvas.pack(side="left", fill="both", expand=True)
        right = ttk.Frame(_pcanvas)
        _pwin = _pcanvas.create_window((0, 0), window=right, anchor="nw")
        right.bind("<Configure>",
                   lambda _e: _pcanvas.configure(
                       scrollregion=_pcanvas.bbox("all")))
        _pcanvas.bind("<Configure>",
                      lambda e: _pcanvas.itemconfig(_pwin, width=e.width))
        # "File:" names the file view for keyboard / screen-reader
        # users (S0) — the text itself had no visible label.
        ttk.Label(right, text="File:").pack(anchor="w")
        self.project_file_view = tk.Text(right, wrap="word", height=10,
                                         state="disabled")
        self.project_file_view.pack(fill="both", expand=True)
        notes_box = ttk.LabelFrame(right, text="Notes (saved as "
                                   "notes.md in the project folder)")
        notes_box.pack(fill="both", expand=True, pady=6)
        self.notes_text = tk.Text(notes_box, wrap="word", height=6)
        self.notes_text.pack(fill="both", expand=True)
        ttk.Button(notes_box, text="Save notes",
                   command=self._save_notes).pack(anchor="w", pady=2)
        tasks_box = ttk.LabelFrame(right, text="Tasks (saved as "
                                   "tasks.md in the project folder)")
        tasks_box.pack(fill="both", expand=True)
        self.task_list = tk.Listbox(tasks_box, width=60, height=6)
        self.task_list.pack(fill="both", expand=True)
        task_row = ttk.Frame(tasks_box)
        task_row.pack(fill="x", pady=2)
        self.task_entry = ttk.Entry(task_row, width=50)
        self.task_entry.pack(side="left", fill="x", expand=True)
        self.task_entry.bind("<Return>",
                             lambda _e: self._add_task())
        ttk.Button(task_row, text="Add task",
                   command=self._add_task).pack(side="left", padx=4)
        ttk.Button(task_row, text="Done / reopen",
                   command=self._toggle_task).pack(side="left")
        # Run the list: one-shot, in a worker thread, never
        # blocking the window. The report lands in the box below.
        run_row = ttk.Frame(tasks_box)
        run_row.pack(fill="x", pady=2)
        self.run_list_btn = ttk.Button(
            run_row, text="Run my list",
            command=self._run_task_list)
        self.run_list_btn.pack(side="left")
        self.stop_list_btn = ttk.Button(
            run_row, text="Stop",
            command=self._stop_task_list, state="disabled")
        self.stop_list_btn.pack(side="left", padx=4)
        ttk.Label(run_row, text="Works through the open tasks in "
                  "order. Buying, posting, sending, logging in and "
                  "private data stay waiting for you.").pack(
                      side="left", padx=6)
        # Steps engine (Stage 1): draft a plan for the picked
        # task (shown first — nothing runs until you say Go),
        # run it, watch its live progress, stop it, or carry on
        # a half-finished job.
        steps_row = ttk.Frame(tasks_box)
        steps_row.pack(fill="x", pady=2)
        self.plan_steps_btn = ttk.Button(
            steps_row, text="Plan steps",
            command=self._plan_steps)
        self.plan_steps_btn.pack(side="left")
        self.go_steps_btn = ttk.Button(
            steps_row, text="Go",
            command=self._go_steps, state="disabled")
        self.go_steps_btn.pack(side="left", padx=4)
        self.carry_on_btn = ttk.Button(
            steps_row, text="Carry on",
            command=self._carry_on_steps, state="disabled")
        self.carry_on_btn.pack(side="left")
        ttk.Label(steps_row, text="Draft a plan for the picked "
                  "task — shown first, nothing runs until Go.").pack(
                      side="left", padx=6)
        self.steps_progress = tk.Text(tasks_box, wrap="word", height=4,
                                      state="disabled")
        self.steps_progress.pack(fill="both", expand=True, pady=2)
        self.task_report = tk.Text(tasks_box, wrap="word", height=6,
                                   state="disabled")
        self.task_report.pack(fill="both", expand=True, pady=2)
        # Routine packs (Stage 4 S2): named checklists, one tap
        # to start. Starting one opens a dated run — it runs
        # nothing by itself. A step that names a real command
        # runs only when the owner taps it, in chat or the CLI.
        packs_box = ttk.LabelFrame(right, text="Routine packs "
                                   "(one tap to start — nothing runs "
                                   "by itself)")
        packs_box.pack(fill="both", expand=True, pady=6)
        self.packs_list = tk.Listbox(packs_box, width=60, height=5)
        self.packs_list.pack(fill="both", expand=True)
        packs_row = ttk.Frame(packs_box)
        packs_row.pack(fill="x", pady=2)
        ttk.Button(packs_row, text="Start pack",
                   command=self._start_pack).pack(side="left")
        ttk.Button(packs_row, text="Refresh packs",
                   command=self._refresh_packs).pack(side="left", padx=4)
        self.pack_run_list = tk.Listbox(packs_box, width=60, height=6)
        self.pack_run_list.pack(fill="both", expand=True)
        step_row = ttk.Frame(packs_box)
        step_row.pack(fill="x", pady=2)
        ttk.Button(step_row, text="Step done",
                   command=lambda: self._pack_step("done")).pack(
                       side="left")
        ttk.Button(step_row, text="Step skipped",
                   command=lambda: self._pack_step("skipped")).pack(
                       side="left", padx=4)
        self._current_pack_run = None
        self._pack_run_steps = []
        self._refresh_packs()
        # Deadlines (V6): plain deadlines.md in the project folder,
        # one per line. The reminders line is quiet text, never a
        # popup; it stays empty when master is
        # off, or the reminders switch is off.
        dl_box = ttk.LabelFrame(right, text="Deadlines (saved as "
                                "deadlines.md in the project folder)")
        dl_box.pack(fill="both", expand=True, pady=6)
        self.deadline_list = tk.Listbox(dl_box, width=60, height=4)
        self.deadline_list.pack(fill="both", expand=True)
        dl_row = ttk.Frame(dl_box)
        dl_row.pack(fill="x", pady=2)
        self.deadline_date_entry = ttk.Entry(dl_row, width=12)
        self.deadline_date_entry.pack(side="left")
        self.deadline_date_entry.insert(0, "YYYY-MM-DD")
        self.deadline_entry = ttk.Entry(dl_row, width=40)
        self.deadline_entry.pack(side="left", fill="x", expand=True,
                                 padx=4)
        ttk.Button(dl_row, text="Add deadline",
                   command=self._add_deadline).pack(side="left")
        ttk.Button(dl_row, text="Done",
                   command=self._done_deadline).pack(side="left", padx=4)
        self.reminders_label = ttk.Label(
            dl_box, text="", wraplength=600, justify="left")
        self.reminders_label.pack(anchor="w", pady=2)
        # Backup status (V6): last backup, next due, and a manual
        # button. The daily backup itself happens on launch (see
        # __init__ above) — this panel only shows it and offers
        # "Backup now" by hand.
        bk_box = ttk.LabelFrame(right, text="Backups (copies of the "
                                "owner's work, under backups/)")
        bk_box.pack(fill="x", pady=6)
        self.backup_status_label = ttk.Label(
            bk_box, text="", wraplength=600, justify="left")
        self.backup_status_label.pack(anchor="w")
        ttk.Button(bk_box, text="Backup now",
                   command=self._backup_now).pack(anchor="w", pady=2)
        ttk.Button(bk_box, text="Export backup…",
                   command=self._manual_backup_export).pack(anchor="w",
                                                            pady=2)
        ttk.Button(bk_box, text="Restore backup…",
                   command=self._manual_backup_restore).pack(anchor="w",
                                                             pady=2)
        self._project_entries = []
        self._project_files = []
        self._refresh_projects()
        self._refresh_backup_status()

    def _refresh_projects(self):
        try:
            self._project_entries = pstore.list_projects(PROJECTS_DIR)
        except Exception:
            self._project_entries = []
        self.project_list.delete(0, "end")
        for e in self._project_entries:
            self.project_list.insert("end", e["name"]
                                     + ("" if e["kind"] == "project"
                                        else "  (file)"))

    def _refresh_packs(self):
        """List the routine packs (Stage 4 S2)."""
        try:
            from tools import routines as routmod
            routmod.ensure_default_packs()
            self._pack_entries = routmod.list_packs()
        except Exception:
            self._pack_entries = []
        self.packs_list.delete(0, "end")
        for p in self._pack_entries:
            self.packs_list.insert(
                "end", "%s (%d steps)%s" % (
                    p["name"], p["steps"],
                    (" — %s" % p["description"])
                    if p["description"] else ""))

    def _start_pack(self):
        sel = self.packs_list.curselection()
        if not sel:
            self._set_status("Pick a routine pack first.")
            return
        name = self._pack_entries[sel[0]]["slug"]

        def _work():
            from tools import routines as routmod
            return routmod.start_pack(name)

        def _done(ok, value):
            if not ok:
                self._set_status("That pack could not start (%s)." % value)
                return
            started, run = value
            if not started:
                self._set_status(run)
                return
            self._current_pack_run = run["id"]
            self._show_pack_run(run)
            self._set_status("Pack %r started — %d steps."
                             % (run["name"], len(run["steps"])))

        self._run_in_thread("Start pack", _work, _done)

    def _show_pack_run(self, run):
        self._pack_run_steps = list(run.get("steps") or [])
        self.pack_run_list.delete(0, "end")
        for step in self._pack_run_steps:
            state = step.get("state", "open")
            mark = {"done": "[x]", "skipped": "[-]"}.get(state, "[ ]")
            self.pack_run_list.insert(
                "end", "%s %s" % (mark, step.get("text", "")))

    def _pack_step(self, state):
        if not self._current_pack_run:
            self._set_status("Start a pack first.")
            return
        sel = self.pack_run_list.curselection()
        if not sel:
            self._set_status("Pick a step first.")
            return
        run_id = self._current_pack_run
        index = sel[0]

        def _work():
            from tools import routines as routmod
            ok, msg = routmod.mark_step(run_id, index, state)
            if not ok:
                return msg
            return routmod.load_run(run_id)

        def _done(ok, value):
            if not ok:
                self._set_status("That step could not be marked (%s)."
                                 % value)
                return
            if not isinstance(value, dict):
                self._set_status(str(value))
                return
            self._show_pack_run(value)

        self._run_in_thread("Pack step", _work, _done)

    def _project_selected(self):
        sel = self.project_list.curselection()
        if not sel:
            return
        entry = self._project_entries[sel[0]]
        if entry["kind"] != "project":
            self._current_project = None
            self._project_files = [entry["path"]]
            self.file_list.delete(0, "end")
            self.file_list.insert("end", entry["name"])
            self._show_project_file(entry["path"])
            return
        self._current_project = entry["path"]
        try:
            self._project_files = pstore.list_project_files(
                entry["path"])
        except Exception:
            self._project_files = []
        self.file_list.delete(0, "end")
        for p in self._project_files:
            self.file_list.insert("end", Path(p).name)
        self.notes_text.delete("1.0", "end")
        self.notes_text.insert("1.0",
                               pstore.read_notes(entry["path"]))
        self._refresh_tasks()
        self._refresh_deadlines()
        self._refresh_reminders()

    def _refresh_tasks(self):
        self.task_list.delete(0, "end")
        if not self._current_project:
            return
        # The task runner's own parse, not the plain store's:
        # it also shows [!] (needs-you) tasks, which the plain
        # store would silently drop from the list.
        parsed = tasksmod.parse_tasks(
            tasksmod.tasks_path(self._current_project))
        for t in parsed["tasks"]:
            marker = {"open": "[ ]", "done": "[x]",
                      "needs_you": "[!]"}[t["status"]]
            self.task_list.insert("end", marker + " " + t["text"])
        self._refresh_steps_resume()

    def _refresh_deadlines(self):
        self.deadline_list.delete(0, "end")
        if not self._current_project:
            return
        for d in trackermod.list_deadlines(self._current_project):
            marker = "[x]" if d["done"] else "[ ]"
            self.deadline_list.insert(
                "end", "%s %s: %s" % (marker, d["date"], d["text"]))

    def _refresh_reminders(self):
        # Quiet text only. reminder_lines() already returns []
        # when master is off, or the reminders
        # switch is off — nothing is ever surfaced then.
        try:
            lines = trackermod.reminder_lines()
        except Exception:
            lines = []
        self.reminders_label.configure(
            text="\n".join(lines) if lines
            else "Nothing is due — no deadlines are coming up.")

    def _refresh_backup_status(self):
        try:
            text = backupmod.status_text()
        except Exception:
            text = ("I could not check the backup status — the "
                    "backups folder may be missing. Nothing was lost.")
        self.backup_status_label.configure(text=text)

    def _add_deadline(self):
        if not self._current_project:
            self._set_status("Pick a project first.")
            return
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        ok, msg, _p = trackermod.add_deadline(
            self._current_project,
            self.deadline_date_entry.get().strip(),
            self.deadline_entry.get())
        if ok:
            self.deadline_entry.delete(0, "end")
        self._set_status(msg)
        self._refresh_deadlines()
        self._refresh_reminders()

    def _done_deadline(self):
        if not self._current_project:
            self._set_status("Pick a project first.")
            return
        sel = self.deadline_list.curselection()
        if not sel:
            self._set_status("Pick a deadline first.")
            return
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        # list_deadlines() is date-sorted; mark by the same order.
        parsed = trackermod.parse_deadlines(
            trackermod.deadlines_path(self._current_project))
        ordered = sorted(parsed["deadlines"],
                         key=lambda d: (d["date"], d["text"]))
        index = parsed["deadlines"].index(ordered[sel[0]])
        ok, msg, _p = trackermod.mark_deadline_done(
            self._current_project, index, "done by hand")
        self._set_status(msg)
        self._refresh_deadlines()
        self._refresh_reminders()

    def _backup_now(self):
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        self._set_status("Backing up …")

        def _work():
            return backupmod.backup_now()

        def _done(ok, value):
            if not ok:
                self._set_status("I could not make that backup (%s) — "
                                 "nothing was lost." % value)
                return
            self._set_status(value.get("message") or "Backed up.")
            self._refresh_backup_status()

        self._run_in_thread("Backing up", _work, _done)

    def _manual_backup_export(self):
        # Manual backup: one portable file she moves herself
        # (Drive, USB, cable — Wren never moves it). The OS
        # picker chooses where it goes, not a typed path.
        from tools import backup as manualmod
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("Wren backup", "*.json"),
                       ("All files", "*.*")],
            initialfile=manualmod.default_filename(),
            title="Export backup — save the file to move yourself")
        if not path:
            return

        def _work():
            return manualmod.export_backup(path)

        def _done(ok, value):
            if not ok:
                self._set_status("I could not make that backup (%s) — "
                                 "nothing was lost." % value)
                return
            self._set_status(value.get("message") or "Backed up.")
            self._refresh_backup_status()

        self._run_in_thread("Exporting backup", _work, _done)

    def _manual_backup_restore(self):
        # Manual restore: the OS picker chooses the file, the
        # manifest is checked before anything is written, and
        # the owner confirms the plan first — the current files
        # are kept aside under backups/ before anything changes.
        from tools import backup as manualmod
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        path = filedialog.askopenfilename(
            defaultextension=".json",
            filetypes=[("Wren backup", "*.json"),
                       ("All files", "*.*")],
            title="Restore backup — pick the file to put back")
        if not path:
            return
        checked = manualmod.validate_backup(path)
        if not checked["ok"]:
            self._set_status(checked["message"])
            return
        names = checked["files"]
        shown = ", ".join(names[:8])
        if len(names) > 8:
            shown += ", … (%d more)" % (len(names) - 8)
        if not messagebox.askyesno(
                "Restore backup?",
                "Restore %d file(s) from this backup?\n%s\n\n"
                "Your current files are kept as a dated copy under "
                "backups/ first, so this can be undone."
                % (len(names), shown)):
            return

        def _work():
            return manualmod.restore_backup(path)

        def _done(ok, value):
            if not ok:
                self._set_status("I could not restore that backup "
                                 "(%s) — nothing was lost." % value)
                return
            self._set_status(value.get("message") or "Restored.")
            self._refresh_backup_status()

        self._run_in_thread("Restoring backup", _work, _done)

    def _file_selected(self):
        sel = self.file_list.curselection()
        if not sel:
            return
        self._show_project_file(self._project_files[sel[0]])

    def _show_project_file(self, path):
        # V26: no Images tab — a picture from a project is shown
        # inline in chat, a drawing opens in the system viewer.
        suffix = Path(path).suffix.lower()
        if suffix in pstore.IMAGE_SUFFIXES:
            if suffix == ".svg":
                self._notify_chat(
                    "Wren", "Opening the drawing: %s" % path)
                _ok, msg = open_external(path)
                if not _ok:
                    self._set_status(msg)
                return
            self._notify_chat(
                "Wren", "Showing %s in chat." % Path(path).name)
            self._append_chat_image(path)
            return
        if suffix in pstore.TEXT_SUFFIXES:
            ok, text = pstore.read_text_file(path)
            self._show_text(self.project_file_view,
                            text if ok else text)
            return
        self._show_text(self.project_file_view,
                        "%s is not shown as text here — open it in "
                        "the system viewer, or in its own program."
                        % Path(path).name)

    def _save_notes(self):
        if not self._current_project:
            self._set_status("Pick a project first.")
            return
        ok, msg = pstore.save_notes(
            self._current_project, self.notes_text.get("1.0", "end"))
        self._set_status(msg)

    def _add_task(self):
        if not self._current_project:
            self._set_status("Pick a project first.")
            return
        ok, msg, _parsed = tasksmod.add_task(
            self._current_project, self.task_entry.get())
        if ok:
            self.task_entry.delete(0, "end")
        self._set_status(msg)
        self._refresh_tasks()

    def _toggle_task(self):
        if not self._current_project:
            self._set_status("Pick a project first.")
            return
        sel = self.task_list.curselection()
        if not sel:
            self._set_status("Pick a task first.")
            return
        parsed = tasksmod.parse_tasks(
            tasksmod.tasks_path(self._current_project))
        index = sel[0]
        if index < 0 or index >= len(parsed["tasks"]):
            self._set_status("That task is not on the list any more.")
            return
        task = parsed["tasks"][index]
        if task["status"] == "needs_you":
            self._set_status("That task needs you — change it in the "
                             "list or run it by hand; it is never "
                             "marked done from here.")
            return
        tpath = tasksmod.tasks_path(self._current_project)
        if task["status"] == "done":
            _ok, msg, _p = tasksmod.mark_open(tpath, index)
        else:
            _ok, msg, _p = tasksmod.mark_done(tpath, index, "done by hand")
        self._set_status(msg)
        self._refresh_tasks()

    def _run_task_list(self):
        """Run the current project's list, one-shot, in a worker
        thread (never blocking the window). Results are posted
        back with root.after(0, ...) like the hands-free loop.
        Stop sets the stop event: the run finishes the task in
        progress, writes its report, and stops."""
        if self._tasks_running:
            self._set_status("A list run is already going — stop it "
                             "first if you want it to end.")
            return
        if not self._current_project:
            self._set_status("Pick a project first.")
            return
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        project = self._current_project
        stop_event = threading.Event()
        self._tasks_stop_event = stop_event
        self._tasks_running = True
        from tools import cancel as cancelmod
        cancelmod.register_job("task list", stop_event)
        self.run_list_btn.configure(state="disabled")
        self.stop_list_btn.configure(state="normal")
        self._set_status("Working through the list …")

        def _work():
            try:
                return tasksmod.run_list(project, stop_event=stop_event)
            except Exception as e:  # never let a thread die silently
                return {"ok": False, "project": Path(project).name,
                        "date": "", "done": 0, "needs_you": 0,
                        "failed": 0, "refused": 0, "lines": [],
                        "malformed": [],
                        "error": "the run itself failed (%s)"
                                 % e.__class__.__name__,
                        "report_path": None}

        def _thread():
            rep = _work()
            self.root.after(0, lambda r=rep: self._task_list_done(r))

        threading.Thread(target=_thread, daemon=True).start()

    def _stop_task_list(self):
        """Stop the running list (or steps job): the task / step in
        progress finishes, its report is written, and the run
        stops."""
        if self._tasks_stop_event is not None:
            self._tasks_stop_event.set()
        if self._steps_stop_event is not None:
            self._steps_stop_event.set()
        self._set_status("Stopping after the task in progress …")

    def _announce_task_report(self, rep):
        """The finished-run summary for chat (V40.7): the full
        run report lives in the Projects tab (and the runs
        file) ONLY — chat gets a short natural summary from
        the brain, in its own words, phrased off the main
        thread. A silence means no chat line at all. Never
        raises."""
        try:
            rep = rep or {}
            facts = ("Project %s, run on %s: %d done, %d need you, "
                     "%d failed, %d refused."
                     % (rep.get("project") or "the list",
                        rep.get("date") or "today",
                        rep.get("done", 0), rep.get("needs_you", 0),
                        rep.get("failed", 0), rep.get("refused", 0)))
            if rep.get("stopped"):
                facts += (" Stopped early: %s"
                          % (rep.get("stop_reason")
                             or "stopped before the list was finished."))
            if rep.get("error"):
                facts += " Run problem: %s" % rep["error"]

            def _work():
                return chatmod.phrase_in_own_words("task_done", facts)

            def _done(ok, value):
                if not ok:
                    return
                words = (value or "").strip()
                if not words:
                    return
                try:
                    chat_ok = chatmod.log_chat_row("helper", words)
                except Exception:
                    chat_ok = False
                try:
                    self._append_chat("Wren", words)
                except Exception:
                    pass
                if not chat_ok:
                    try:
                        self._set_status(
                            self._status_var.get()
                            + " I could not write this run to the "
                              "chat log — the report is still in the "
                              "Projects tab and in the runs file.")
                    except Exception:
                        pass

            self._run_in_thread("Thinking", _work, _done)
        except Exception:
            pass

    def _task_list_done(self, rep):
        """Main thread only: the worker thread posted this with
        root.after(0, ...). Shows the report, refreshes the list,
        and frees the buttons. The full report goes to the
        Projects tab only; chat gets a short natural summary
        from the brain (see _announce_task_report, V40.7)."""
        self._tasks_running = False
        self._tasks_stop_event = None
        from tools import cancel as cancelmod
        cancelmod.unregister_job("task list")
        try:
            self.run_list_btn.configure(state="normal")
            self.stop_list_btn.configure(state="disabled")
        except Exception:
            pass
        text = tasksmod.format_report(rep)
        if rep.get("report_path"):
            text += "\nReport written to %s" % rep["report_path"]
        self._announce_task_report(rep)
        self._show_text(self.task_report, text)
        self._refresh_tasks()
        if rep.get("error"):
            self._set_status(rep["error"])
        elif rep.get("stopped"):
            self._set_status("List run stopped — the tasks left open "
                             "stay on the list.")
        else:
            self._set_status("List run finished: %d done, %d need you, "
                             "%d failed."
                             % (rep.get("done", 0),
                                rep.get("needs_you", 0),
                                rep.get("failed", 0)))

    # -- steps engine (Stage 1) ------------------------------------

    def _steps_selected_task(self):
        """The picked task: (index, task dict) or (None, None)."""
        if not self._current_project:
            self._set_status("Pick a project first.")
            return None, None
        sel = self.task_list.curselection()
        if not sel:
            self._set_status("Pick a task first.")
            return None, None
        parsed = tasksmod.parse_tasks(
            tasksmod.tasks_path(self._current_project))
        index = sel[0]
        if index < 0 or index >= len(parsed["tasks"]):
            self._set_status("That task is not on the list any more.")
            return None, None
        return index, parsed["tasks"][index]

    def _plan_steps(self):
        """Draft a plan for the picked task, in a worker thread
        (the brain may take a while). The plan is shown in the
        Projects tab and in chat, and Go is enabled — nothing
        runs until Go."""
        if self._steps_running:
            self._set_status("A steps job is already going — stop it "
                             "first if you want it to end.")
            return
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        gate = stepsmod.automation_gate(switches_info.read_switches())
        if gate:
            self._set_status(gate)
            return
        index, task = self._steps_selected_task()
        if task is None:
            return
        if task["status"] != "open":
            self._set_status("That task is %s — only an open task "
                             "gets a plan." % task["status"])
            return
        project = self._current_project

        def _work():
            job, err = stepsmod.draft_plan(task["text"], project=project,
                                           task_index=index)
            if err:
                return None, err
            stepsmod.bind_job_to_task(job, project, index,
                                      task["text"])
            stepsmod.save_job(job)
            return job, None

        def _done(ok, value):
            if not ok:
                self._set_status("I could not draft that plan (%s) — "
                                 "nothing ran." % value)
                return
            job, err = value
            if err:
                self._set_status(err)
                return
            self._steps_job = job
            try:
                tasksmod.attach_steps(
                    tasksmod.tasks_path(project), index, job["steps"])
            except Exception:
                pass
            text = stepsmod.format_plan(job)
            self._show_text(self.task_report, text)
            self._show_text(self.steps_progress,
                            "\n".join(stepsmod.progress_lines(job)))
            try:
                self._notify_chat("Wren", text)
            except Exception:
                pass
            self.go_steps_btn.configure(state="normal")
            self._set_status("Plan shown — say Go to run it, or edit "
                             "the steps in tasks.md first.")
            self._refresh_tasks()

        self._run_in_thread("Drafting a plan", _work, _done)

    def _go_steps(self):
        """The owner says go: approve the shown plan and run it,
        one step at a time, in a worker thread. The live progress
        list and the status bar name the app + the step while it
        runs; Stop finishes the step in progress, saves state,
        and stops."""
        job = self._steps_job
        if job is None:
            self._set_status("No plan waiting — draft one with Plan "
                             "steps first.")
            return
        if self._steps_running:
            self._set_status("A steps job is already going.")
            return
        job, err = stepsmod.approve_plan(job)
        if err:
            self._set_status(err)
            return
        self._steps_job = job
        self._steps_running = True
        self.go_steps_btn.configure(state="disabled")
        self.plan_steps_btn.configure(state="disabled")
        self.stop_list_btn.configure(state="normal")
        stop_event = threading.Event()
        self._steps_stop_event = stop_event
        from tools import cancel as cancelmod
        cancelmod.register_job("steps job", stop_event)

        def _on_step(j):
            # Worker thread: post the progress update to the main
            # thread, like the list run does.
            try:
                self.root.after(0, lambda jj=j: self._steps_progress(jj))
            except Exception:
                pass
            # Between-steps pause point (Bunny's queue, Nov 22):
            # answer anything waiting, then carry on with the
            # next step. Posted to the main thread, like the
            # progress update — never run in the worker.
            try:
                self.root.after(0, self._drain_input_queue)
            except Exception:
                pass

        def _work():
            try:
                return stepsmod.run_job(
                    job, switches=switches_info.read_switches(),
                    stop_event=stop_event, on_step=_on_step)
            except Exception as e:  # never let a thread die silently
                return {"ok": False, "project": Path(job.get("project") or "").name,
                        "date": "", "done": 0, "needs_you": 0,
                        "failed": 0, "refused": 0, "lines": [],
                        "malformed": [],
                        "error": "the job itself failed (%s)"
                                 % e.__class__.__name__,
                        "report_path": None}

        def _thread():
            rep = _work()
            try:
                self.root.after(0, lambda r=rep: self._steps_job_done(r))
            except Exception:
                pass

        threading.Thread(target=_thread, daemon=True).start()

    def _steps_progress(self, job):
        """Main thread only: the live progress list + the running
        indicator (plain words) in the status bar."""
        try:
            self._show_text(self.steps_progress,
                            "\n".join(stepsmod.progress_lines(job)))
            self._set_status(stepsmod.status_line(job))
        except Exception:
            pass

    def _steps_job_done(self, rep):
        """Main thread only: the worker thread posted this with
        root.after(0, ...). Shows the report, refreshes the list,
        and frees the buttons. The full report goes to the
        Projects tab only; chat gets a short natural summary
        from the brain (see _announce_task_report, V40.7)."""
        self._steps_running = False
        self._steps_stop_event = None
        from tools import cancel as cancelmod
        cancelmod.unregister_job("steps job")
        try:
            self.plan_steps_btn.configure(state="normal")
            self.stop_list_btn.configure(state="disabled")
        except Exception:
            pass
        text = tasksmod.format_report(rep)
        if rep.get("report_path"):
            text += "\nReport written to %s" % rep["report_path"]
        self._announce_task_report(rep)
        self._show_text(self.task_report, text)
        if self._steps_job is not None:
            self._show_text(self.steps_progress,
                            "\n".join(stepsmod.progress_lines(
                                self._steps_job)))
            self._set_status(stepsmod.status_line(self._steps_job))
        self._refresh_tasks()
        self._refresh_steps_resume()
        if rep.get("error"):
            self._set_status(rep["error"])
        elif rep.get("stopped"):
            self._set_status("Steps job stopped — state saved, carry "
                             "on from the Projects tab when ready.")
        else:
            self._set_status("Steps job finished: %d done, %d need "
                             "you, %d failed."
                             % (rep.get("done", 0),
                                rep.get("needs_you", 0),
                                rep.get("failed", 0)))

    def _announce_resume(self, job):
        """Announce a half-finished job found on reopen (V40.7):
        the BRAIN phrases the carry-on ask in its own words,
        from the job's facts — never a fixed template. The
        Carry-on instruction is plain UI text, shown as its
        own line whether or not the brain says anything, so
        the owner always knows the job is waiting. Never a
        popup, never auto-resumed. Never raises."""
        try:
            facts = stepsmod.resume_facts(job)
            task = (facts.get("task") or "").strip()
            facts_text = "Half-finished job"
            if task:
                facts_text += ": %s" % task
            facts_text += " — %d of %d steps done." % (
                facts.get("done", 0), facts.get("total", 0))
            instruction = ("Use the Carry on button on the "
                           "Projects tab when you want to carry "
                           "on — nothing runs until then.")

            def _work():
                return chatmod.phrase_in_own_words(
                    "resume", facts_text)

            def _done(ok, value):
                words = (value or "").strip() if ok else ""
                if words:
                    try:
                        self._notify_chat("Wren", words)
                    except Exception:
                        pass
                try:
                    self._notify_chat("Wren", instruction)
                except Exception:
                    pass

            self._run_in_thread("Thinking", _work, _done)
        except Exception:
            pass

    def _carry_on_steps(self):
        """The owner's yes to a half-finished job. A job whose
        plan was already approved carries on straight away; a
        job whose plan was never approved shows its plan and
        waits for Go instead — a plan that was never shown
        never runs."""
        try:
            unfinished = stepsmod.find_unfinished_jobs()
        except Exception:
            unfinished = []
        if not unfinished:
            self._set_status("No half-finished job to carry on with.")
            return
        if self._steps_running:
            self._set_status("A steps job is already going.")
            return
        job = unfinished[0]
        self._steps_job = job
        if job.get("status") in ("awaiting_approval", "draft"):
            text = stepsmod.format_plan(job)
            self._show_text(self.task_report, text)
            self._show_text(self.steps_progress,
                            "\n".join(stepsmod.progress_lines(job)))
            self.go_steps_btn.configure(state="normal")
            self._set_status("That plan was never approved — read it "
                             "above, then say Go.")
            return
        self._go_steps()

    def _refresh_steps_resume(self):
        """Enable Carry on when a half-finished job exists."""
        try:
            unfinished = stepsmod.find_unfinished_jobs()
        except Exception:
            unfinished = []
        try:
            self.carry_on_btn.configure(
                state="normal" if unfinished else "disabled")
        except Exception:
            pass


def main():
    """Entry point: a missing tkinter is a plain message, not a
    traceback. On Linux the system package is python3-tk; on
    Windows reinstall Python with Tcl/Tk included."""
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("The graphical window needs tkinter, which is not "
              "installed here.")
        print("  Linux: install the python3-tk system package, then "
              "run this again.")
        print("  Windows: reinstall Python with the Tcl/Tk option "
              "included (it is on by default).")
        print("The command-line version still works: python3 main.py")
        return 1
    root = tk.Tk()
    WrenGui(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
