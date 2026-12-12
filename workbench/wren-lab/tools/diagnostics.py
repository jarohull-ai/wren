"""Diagnostics page for Wren PC (V15, #25).

One green/red page assembling the status functions that
already exist — brain, voice, embedder, store, switches,
slots, backup — into plain-English checks with a fix hint
each. A check never opens the camera or mic, never touches
the network; it only reads status.

Each item: {"name", "ok", "detail", "fix"}. The CLI
`diagnostics` command and the GUI Diagnostics tab render the
same list. Stdlib only. Never raises — a status function that
fails becomes a red item, not a crash.
"""

import json
from pathlib import Path


class DiagnosticItem:
    def __init__(self, name, ok, detail, fix=""):
        self.name = name
        self.ok = bool(ok)
        self.detail = detail or ""
        self.fix = fix or ""

    def as_dict(self):
        return {"name": self.name, "ok": self.ok,
                "detail": self.detail, "fix": self.fix}


def _item(name, ok, detail, fix=""):
    return DiagnosticItem(name, ok, detail, fix)


def _safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as e:
        return {"_error": str(e)}


def check_all(base_dir=None, switches=None):
    """Every check, in display order. base_dir is the tree root
    (defaults to the wren-v8-build tree)."""
    base = Path(base_dir) if base_dir else Path(__file__).resolve().parent.parent
    items = []
    # Brain / models.
    try:
        from tools import brain
        status = brain.status() or {}
        model = status.get("model") or status.get("chat_model")
        if model:
            items.append(_item("Brain model", True,
                               "Loaded: %s." % model))
        else:
            items.append(_item("Brain model", False,
                               "No brain model is loaded.",
                               "Load a model slot (slots load) or put a model file in models/."))
    except Exception as e:
        items.append(_item("Brain model", False,
                           "I could not check the brain (%s)." % e,
                           "Try the status command and read the error."))
    # Voice.
    try:
        from tools import voice
        st = voice.voice_status() or {}
        if st.get("available"):
            items.append(_item("Voice", True, "Voice is available."))
        else:
            items.append(_item("Voice", False,
                               st.get("reason") or "Voice is not available.",
                               "Check the voice model files in models/ and the voice switch."))
    except Exception as e:
        items.append(_item("Voice", False,
                           "I could not check voice (%s)." % e,
                           "Try the voice status command."))
    # Memory store.
    try:
        from tools import forever_memory as fm
        store = fm.load_memories()
        diag = fm.diagnostics(store) or {}
        live = len(fm.live_rows(store))
        items.append(_item("Memory store", True,
                           "%d live memory rows. Store: %s."
                           % (live, diag.get("storage",
                                            "unknown"))))
        if diag.get("problems"):
            items.append(_item("Memory health", False,
                               "; ".join(str(p) for p in diag["problems"][:3]),
                               "Run a day review — it scans for contradictions."))
        else:
            items.append(_item("Memory health", True,
                               "No problems found in the memory store."))
    except Exception as e:
        items.append(_item("Memory store", False,
                           "I could not read memories (%s)." % e,
                           "Check self/memories.json — a corrupt file starts empty, nothing is deleted."))
    # Retrieval timing (Stage 4 S1): how long memory retrieval
    # alone takes — the keyword + semantic legs, no brain — so a
    # slowdown in answering can be blamed on retrieval or on the
    # brain, instead of guessed at.
    try:
        import time as _time

        from tools import forever_memory as fm
        store = fm.load_memories()
        rows = len(fm.live_rows(store))
        probes = ("what does Nadia keep?",
                  "who fixes bicycles?",
                  "what do I like?")
        times = []
        for q in probes:
            t0 = _time.perf_counter()
            fm.retrieve(store, q, top_k=5)
            times.append((_time.perf_counter() - t0) * 1000)
        times.sort()
        median = times[len(times) // 2]
        if rows == 0:
            items.append(_item(
                "Retrieval timing", True,
                "No memory rows to search yet — retrieval took "
                "%.1f ms on an empty store." % median))
        else:
            items.append(_item(
                "Retrieval timing", True,
                "Retrieval (no brain) took %.1f ms (median of %d "
                "probes) over %d live rows."
                % (median, len(times), rows)))
    except Exception as e:
        items.append(_item("Retrieval timing", False,
                           "I could not time retrieval (%s)." % e,
                           "Memory search still works — this is only the timing check."))
    # Vector search / embedder.
    try:
        from tools import vector_search as vs
        st = vs.status() if hasattr(vs, "status") else {}
        if isinstance(st, dict) and st.get("present"):
            items.append(_item("Semantic search", True,
                               st.get("status") or "Embedder ready."))
        else:
            items.append(_item("Semantic search", False,
                               "No embedder file found — keyword search still works.",
                               "Put the MiniLM embedder file in models/ (see models-we-use-with-links.txt)."))
    except Exception as e:
        items.append(_item("Semantic search", False,
                           "I could not check the embedder (%s)." % e,
                           "Keyword search still works without it."))
    # Memory re-ranker (Stage 1): the cross-encoder that re-reads
    # the search shortlist. Always on (Bunny, Nov 11 ~23:55 CST:
    # memory stuff always works, no switches); a missing model
    # file is not a failure — search runs in fused order.
    try:
        from tools import reranker as rkmod
        st = rkmod.status() if hasattr(rkmod, "status") else {}
        if isinstance(st, dict) and st.get("present") \
                and st.get("switch_on"):
            items.append(_item("Memory re-ranker", True,
                               st.get("status") or "Re-ranker ready."))
        else:
            items.append(_item(
                "Memory re-ranker", True,
                (st.get("status") or "Re-ranker off — search runs in "
                 "fused order.")
                if isinstance(st, dict) else
                "Re-ranker off — search runs in fused order.",
                ""))
    except Exception as e:
        items.append(_item("Memory re-ranker", False,
                           "I could not check the re-ranker (%s)." % e,
                           "Search still works in fused order without it."))
    # Slots.
    try:
        from tools import slots
        summary = slots.slots_summary() or {}
        loaded = summary.get("loaded") or []
        waiting = summary.get("waiting") or []
        ram = summary.get("system_ram_gb")
        ram_text = ("%.1f GB of measured RAM" % ram if ram
                    else "RAM that could not be measured")
        items.append(_item(
            "Model slots", True,
            "Loaded now (%d): %s — estimated resident RAM %.2f GB. "
            "Waiting (%d): %s. System RAM: %s."
            % (len(loaded), ", ".join(loaded) or "nothing",
               summary.get("estimated_loaded_gb") or 0.0,
               len(waiting), ", ".join(waiting) or "nothing",
               ram_text)))
    except Exception as e:
        items.append(_item("Model slots", False,
                           "I could not check slots (%s)." % e,
                           "Try the slots command."))
    # Switches.
    try:
        sw = switches
        if sw is None:
            sw = json.loads((base / "self" / "switches.json").read_text())
        items.append(_item("Switches", True,
                           "Master %s, network %s."
                           % ("ON" if sw.get("master") else "OFF",
                              "ON" if sw.get("network") else "OFF")))
    except Exception:
        items.append(_item("Switches", True,
                           "Using the built-in switch defaults."))
    # Backup state.
    try:
        from tools import backup_log as blog
        from tools import work_backup as backupmod
        last = backupmod.last_backup()
        lines = blog.summary()
        detail = ("Last backup: %s. %s" % (
            last or "none yet", lines[0] if lines else ""))
        items.append(_item("Backups", bool(last), detail,
                           "" if last else "Run backup now to make the first one."))
    except Exception as e:
        items.append(_item("Backups", False,
                           "I could not check backups (%s)." % e,
                           "Try the backup command."))
    # Camera / vision honesty (never opens either — the check is
    # one call, cached, so a missing camera stays quiet).
    try:
        from tools import looker, vision
        _cam = looker.camera_available()
        items.append(_item("Camera", _cam,
                           "A camera was found." if _cam
                           else "No camera found on this machine — look-and-talk stays off.",
                           "" if _cam
                           else "Look-and-talk needs a camera; everything else still works."))
        items.append(_item("Vision OCR", vision.ocr_available(),
                           "Tesseract is installed — pictures can be read."
                           if vision.ocr_available()
                           else "Tesseract is not installed — no OCR in pictures.",
                           "" if vision.ocr_available()
                           else "Install tesseract to read text in pictures; the VLM can still describe them."))
    except Exception as e:
        items.append(_item("Camera / vision", False,
                           "I could not check them (%s)." % e, ""))
    # The daemon (Stage 4 S8): the earning record is the
    # owner's judgment, not a start gate — the daemon runs
    # when the switches allow it, and the record says whether
    # it deserves to. So "not earned yet" is the expected
    # state, not a failure: this item is red only when the
    # daemon is revoked or the record cannot be read. It
    # never claims "Stopped" — this check cannot see whether
    # another process (the GUI) has a daemon thread running.
    try:
        from tools import daemon as daemonmod
        earned = daemonmod.earned_status(base)
        if earned.get("revoked"):
            items.append(_item(
                "Daemon (Tier C)", False,
                "The daemon will not run — revoked. %s"
                % earned["reason"],
                "Un-revoke the candidate to let the daemon run "
                "again."))
        elif earned.get("reason") == \
                "The earning record could not be read.":
            items.append(_item(
                "Daemon (Tier C)", False,
                "I could not read the earning record.",
                "Check the trust record the daemon reads."))
        else:
            try:
                sw = switches
                if sw is None:
                    sw = json.loads(
                        (base / "self" / "switches.json")
                        .read_text())
            except Exception:
                sw = {}
            gates = []
            if (sw or {}).get("master") is False:
                gates.append("Master is OFF")
            if not (sw or {}).get("background_jobs"):
                gates.append("background-jobs is OFF")
            if not (sw or {}).get("unattended"):
                gates.append("unattended is OFF")
            detail = "Not earned yet. %s" % earned["reason"]
            if gates:
                detail += (" The switches would not start it now: "
                           "%s." % ", ".join(gates))
            else:
                detail += (" The switches allow it to start with "
                           "the program.")
            items.append(_item("Daemon (Tier C)", True, detail, ""))
    except Exception as e:
        items.append(_item("Daemon (Tier C)", False,
                           "I could not check the daemon (%s)." % e,
                           ""))
    return [i.as_dict() for i in items]


def report_text(items, app_name="Wren for PC"):
    """The diagnostics page as plain text."""
    lines = ["%s — diagnostics:" % app_name]
    for item in items:
        mark = "OK " if item.get("ok") else "NO "
        lines.append("[%s] %s — %s" % (mark, item.get("name"),
                                       item.get("detail")))
        if not item.get("ok") and item.get("fix"):
            lines.append("      Fix: %s" % item["fix"])
    return "\n".join(lines)
