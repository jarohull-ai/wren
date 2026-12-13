#!/usr/bin/env python3
"""Stdio JSON-lines bridge between Wren (Python) and the native Qt6/QML UI.

Zero HTTP servers, zero open ports — the Qt app spawns this script via QProcess
and exchanges one JSON object per line over stdin/stdout.
"""

import json
import os
import select
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

# Ensure local Ollama never routes through an HTTP proxy.
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
    os.environ.pop(_k, None)

from tools import brain, ollama  # noqa: E402

SWITCHES_PATH = BASE / "self" / "switches.json"
MEMORIES_PATH = BASE / "self" / "memories.json"
HEARTBEAT_PATH = BASE / "self" / "system_heartbeat.json"
CHAT_HISTORY_PATH = BASE / "self" / "qt_chat_history.json"
PENDING_OFFER_PATH = BASE / "self" / "pending_offer.json"
AUTONOMY_CHECKPOINT_PATH = BASE / "self" / "autonomy_checkpoint.json"
GOOSE_LOG_PATH = BASE / "runs" / "goose-commands.jsonl"
_LAST_CHAT_ACTIVITY_TS = 0.0
SCHEDULE_PATH = BASE / "self" / "schedule.json"
TASKS_PATH = BASE / "self" / "tasks.md"
VOICES_DIR = BASE / "voices"
DEFAULT_OLLAMA_MODEL = "gemma4:e4b-it-qat"
_PREV_CPU = None


def _vault_dir() -> Path:
    obs = Path.home() / "Documents" / "Obsidian Vault"
    if obs.is_dir():
        return obs
    fallback = BASE / "self" / "vault"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _safe_vault_path(rel: str) -> Path | None:
    root = _vault_dir().resolve()
    name = (rel or "").strip().lstrip("/\\")
    if not name:
        return None
    if not name.endswith(".md"):
        name += ".md"
    target = (root / name).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target


def _list_vault_notes(limit: int = 80) -> list[dict]:
    root = _vault_dir()
    out = []
    try:
        files = [
            p for p in root.rglob("*.md")
            if not any(part.startswith(".") for part in p.relative_to(root).parts)
        ]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files[:limit]:
            rel = str(p.relative_to(root))
            out.append({"path": rel, "name": p.stem})
    except Exception:
        pass
    return out


def _vault_rag_context(query: str, max_hits: int = 4) -> str:
    import re
    words = [w.lower() for w in re.findall(r"[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ0-9_]{3,}", query or "")]
    if not words:
        return ""
    scored = []
    sources = [
        ("Vault", _vault_dir(), (".md",)),
        ("Workbench", BASE / "workbench", (".py", ".md", ".txt", ".json")),
    ]
    for tag, root, exts in sources:
        if not root.exists():
            continue
        try:
            for p in root.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in exts:
                    continue
                rel_parts = p.relative_to(root).parts
                if any(part.startswith(".") or part in ("__pycache__", "node_modules", ".venv") for part in rel_parts):
                    continue
                try:
                    if p.stat().st_size > 131_072:
                        continue
                    raw = p.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                low = raw.lower()
                rel_str = str(p.relative_to(root))
                name_low = rel_str.lower()
                score = sum(4 for w in words if w in name_low) + sum(min(5, low.count(w)) for w in words)
                if score > 0:
                    snippet = re.sub(r"\s+", " ", raw).strip()[:420]
                    scored.append((score, f"[{tag}] {rel_str}", snippet))
        except Exception:
            continue
    if not scored:
        return ""
    scored.sort(key=lambda x: x[0], reverse=True)
    parts = [f"- {name}: {snip}" for _, name, snip in scored[:max_hits]]
    return "[Relevant Vault & Workbench context:\n" + "\n".join(parts) + "\n]\n"

# Curated LLM & TTS catalog for UMBRA/Hermes-style hardware-matched recommendations.
LLM_CATALOG = [
    {"id": "gemma4:e4b-it-qat", "label": "Gemma 4 E4B (QAT)", "ram_gb": 6.5, "lang": "PL / EN", "role": "Fast daily chat & Polish"},
    {"id": "gemma4:12b-it-qat", "label": "Gemma 4 12B (QAT)", "ram_gb": 10.0, "lang": "PL / EN", "role": "Best Polish quality & reasoning"},
    {"id": "gemma3:4b", "label": "Gemma 3 4B", "ram_gb": 4.0, "lang": "PL / EN", "role": "Lightweight fallback"},
    {"id": "llama3.2:3b", "label": "Llama 3.2 3B", "ram_gb": 2.5, "lang": "EN / basic PL", "role": "Ultra-fast minimal RAM"},
    {"id": "gemma3:1b", "label": "Gemma 3 1B", "ram_gb": 1.2, "lang": "EN / basic PL", "role": "Tiny edge model"},
]

TTS_CATALOG = [
    {"id": "pl-PL-ZofiaNeural", "label": "Edge Neural · Zofia (PL)", "engine": "edge-tts", "lang": "PL", "size_mb": 0, "role": "Naturalny polski głos kobiecy (neural)"},
    {"id": "pl-PL-MarekNeural", "label": "Edge Neural · Marek (PL)", "engine": "edge-tts", "lang": "PL", "size_mb": 0, "role": "Naturalny polski głos męski (neural)"},
    {"id": "pl_PL-darkman-medium", "label": "Piper Offline · Darkman (PL)", "engine": "piper", "lang": "PL", "size_mb": 63, "role": "100% offline polski głos męski"},
    {"id": "en-US-AriaNeural", "label": "Edge Neural · Aria (EN)", "engine": "edge-tts", "lang": "EN", "size_mb": 0, "role": "Natural English female voice"},
]

DEFAULT_VOICE = "pl-PL-ZofiaNeural"
_SPEAK_LOCK = threading.Lock()
_SPEAK_PROCS: list[subprocess.Popen] = []
_SPEAK_GEN = 0
_SPEAK_ACTIVE = False
_SPEAK_ENDED_AT = 0.0
_LAST_NOTIFIED: dict[str, float] = {}


def _notify_alerts(alerts: list[str]) -> None:
    now = time.monotonic()
    for msg in alerts:
        prev = _LAST_NOTIFIED.get(msg, 0.0)
        if now - prev < 300.0:
            continue
        _LAST_NOTIFIED[msg] = now
        try:
            subprocess.Popen(
                ["notify-send", "-a", "Wren", "-u", "critical", "Wren Heartbeat Alert", msg],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

_GPU_CACHE = None


def _detect_gpu() -> str:
    global _GPU_CACHE
    if _GPU_CACHE is not None:
        return _GPU_CACHE
    try:
        out = subprocess.check_output(["lspci"], text=True, timeout=2)
        for line in out.splitlines():
            if "VGA" in line or "3D" in line or "Display" in line:
                parts = line.split(":", 2)
                _GPU_CACHE = parts[-1].strip() if parts else line.strip()
                return _GPU_CACHE
    except Exception:
        pass
    _GPU_CACHE = "CPU / unknown GPU"
    return _GPU_CACHE


def _read_switches() -> dict:
    try:
        if SWITCHES_PATH.exists():
            return json.loads(SWITCHES_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"master": True, "tools": True}


def _read_live_memories(limit: int = 50) -> list:
    try:
        if MEMORIES_PATH.exists():
            data = json.loads(MEMORIES_PATH.read_text(encoding="utf-8"))
            rows = data.get("rows", []) if isinstance(data, dict) else []
            live = [r for r in rows if isinstance(r, dict) and r.get("status") == "live"]
            return [{"id": r.get("id", 0), "text": r.get("text", ""), "date": r.get("date", "")} for r in live[-limit:]]
    except Exception:
        pass
    return []


def _ram_gb() -> float:
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / (1024 * 1024), 1)
    except Exception:
        pass
    return 0.0


def _ram_used_pct() -> float:
    try:
        total = avail = 0
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    avail = int(line.split()[1])
        if total > 0:
            return round(((total - avail) / total) * 100.0, 1)
    except Exception:
        pass
    return 0.0


def _cpu_pct() -> float:
    global _PREV_CPU
    try:
        with open("/proc/stat", encoding="utf-8") as fh:
            parts = fh.readline().split()[1:8]
        vals = [int(x) for x in parts]
        idle = vals[3] + vals[4]
        total = sum(vals)
        prev = _PREV_CPU
        _PREV_CPU = (total, idle)
        if prev is not None and total > prev[0]:
            dt = total - prev[0]
            di = idle - prev[1]
            return round(((dt - di) / dt) * 100.0, 1)
    except Exception:
        pass
    return 0.0


def _battery_pct() -> int:
    try:
        ps = Path("/sys/class/power_supply")
        if ps.exists():
            for bat in sorted(ps.glob("BAT*")):
                cap = bat / "capacity"
                if cap.exists():
                    return int(cap.read_text(encoding="utf-8").strip())
    except Exception:
        pass
    return -1


def _disk_usage(path: str = "/") -> tuple[float, float]:
    try:
        du = shutil.disk_usage(path)
        if du.total > 0:
            used_pct = round((du.used / du.total) * 100.0, 1)
            free_gb = round(du.free / (1024 ** 3), 1)
            return used_pct, free_gb
    except Exception:
        pass
    return 0.0, 0.0


def _read_tasks() -> list[dict]:
    try:
        from tools import tasks as wren_tasks
        parsed = wren_tasks.parse_tasks(TASKS_PATH)
        out = []
        for idx, t in enumerate(parsed.get("tasks", [])):
            out.append({
                "index": idx,
                "text": t.get("text", ""),
                "status": t.get("status", "open"),
                "note": t.get("note") or "",
                "date": t.get("date") or "",
            })
        return out
    except Exception:
        return []


_VRAM_CACHE: float | None = None


def _detect_vram_gb() -> float:
    global _VRAM_CACHE
    if _VRAM_CACHE is not None:
        return _VRAM_CACHE
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2,
        ).strip().splitlines()[0]
        _VRAM_CACHE = round(float(out) / 1024.0, 1)
    except Exception:
        _VRAM_CACHE = 0.0
    return _VRAM_CACHE


def _fit_badge(need_ram: float, total_ram: float) -> str:
    vram = _detect_vram_gb()
    if vram > 0:
        if need_ram <= vram * 0.75:
            return "PERFECT"
        if need_ram <= vram * 0.95:
            return "GOOD"
        return "HEAVY"
    if total_ram <= 0:
        return "OK"
    if need_ram <= total_ram * 0.35:
        return "PERFECT"
    if need_ram <= total_ram * 0.65:
        return "GOOD"
    return "HEAVY"


def _build_recommendations(installed_models: list, total_ram: float, active_model: str) -> tuple:
    installed_set = set(installed_models)
    llms = []
    seen = set()
    for item in LLM_CATALOG:
        mid = item["id"]
        seen.add(mid)
        llms.append({
            "id": mid,
            "label": item["label"],
            "ram_gb": item["ram_gb"],
            "lang": item["lang"],
            "role": item["role"],
            "fit": _fit_badge(item["ram_gb"], total_ram),
            "installed": mid in installed_set,
            "active": mid == active_model,
        })
    for mid in installed_models:
        if mid not in seen:
            llms.append({
                "id": mid,
                "label": mid,
                "ram_gb": 4.0,
                "lang": "Local",
                "role": "Installed in Ollama",
                "fit": "GOOD",
                "installed": True,
                "active": mid == active_model,
            })

    # Append configured Cloud API models (auto-detected from self/api_keys.json)
    try:
        from tools import cloud_api
        for prov_info in cloud_api.list_configured():
            for spec in prov_info["models"]:
                llms.append({
                    "id": spec,
                    "label": f"{prov_info['label']} · {spec.split(':', 2)[-1]}",
                    "ram_gb": 0.0,
                    "lang": "PL / EN",
                    "role": f"Cloud API ({prov_info['masked']})",
                    "fit": "CLOUD",
                    "installed": True,
                    "active": spec == active_model,
                })
    except Exception:
        pass

    installed_voices = set()
    if VOICES_DIR.exists():
        for p in VOICES_DIR.glob("*.onnx"):
            installed_voices.add(p.stem)
    active_voice = _read_switches().get("tts_voice") or DEFAULT_VOICE
    voices = []
    for v in TTS_CATALOG:
        is_installed = (v["engine"] == "edge-tts") or (v["id"] in installed_voices)
        voices.append({
            **v,
            "installed": is_installed,
            "active": v["id"] == active_voice,
        })
    return llms, voices


def _clean_tts_text(text: str) -> str:
    import re
    t = re.sub(r"[*_`#]+", "", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= 6000:
        return t
    cut = t[:6000]
    last_end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: last_end + 1] if last_end > 200 else cut


def _stop_speaking() -> int:
    global _SPEAK_GEN
    with _SPEAK_LOCK:
        _SPEAK_GEN += 1
        gen = _SPEAK_GEN
        procs = list(_SPEAK_PROCS)
        _SPEAK_PROCS.clear()
    for p in procs:
        try:
            if p.poll() is None:
                p.terminate()
            p.wait(timeout=1)
        except Exception:
            try:
                p.kill()
                p.wait(timeout=1)
            except Exception:
                pass
    return gen


def _register_speak_proc(proc: subprocess.Popen, gen: int) -> bool:
    with _SPEAK_LOCK:
        if gen != _SPEAK_GEN:
            try:
                proc.terminate()
                proc.wait(timeout=1)
            except Exception:
                pass
            return False
        _SPEAK_PROCS.append(proc)
        return True


def _unregister_speak_proc(proc: subprocess.Popen) -> None:
    with _SPEAK_LOCK:
        if proc in _SPEAK_PROCS:
            _SPEAK_PROCS.remove(proc)


def _speak_worker(clean: str, vid: str, gen: int) -> None:
    import shutil
    edge_candidates = [
        str(BASE / ".venv" / "bin" / "edge-tts"),
        os.path.expanduser("~/.local/bin/edge-tts"),
        shutil.which("edge-tts") or "",
    ]
    edge_bin = next((p for p in edge_candidates if p and os.path.exists(p)), "")
    piper_candidates = [
        str(BASE / ".venv" / "bin" / "piper"),
        os.path.expanduser("~/.local/bin/piper"),
        shutil.which("piper") or "",
    ]
    piper_bin = next((p for p in piper_candidates if p and os.path.exists(p)), "")
    tmp_mp3 = "/tmp/wren-tts.mp3"
    if vid.endswith("Neural") and edge_bin:
        try:
            tts = subprocess.Popen(
                [edge_bin, "--voice", vid, "--text", clean, "--write-media", tmp_mp3],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if not _register_speak_proc(tts, gen):
                return
            rc = tts.wait()
            _unregister_speak_proc(tts)
            if rc != 0:
                return
            with _SPEAK_LOCK:
                if gen != _SPEAK_GEN:
                    return
            mpv = subprocess.Popen(
                ["mpv", "--no-video", "--really-quiet", tmp_mp3],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if not _register_speak_proc(mpv, gen):
                return
            mpv.wait()
            _unregister_speak_proc(mpv)
        except Exception:
            pass
    elif os.path.exists(piper_bin):
        onnx = VOICES_DIR / f"{vid}.onnx"
        if not onnx.exists():
            return
        try:
            piper = subprocess.Popen(
                [piper_bin, "--model", str(onnx), "--length_scale", "0.92", "--output-raw"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            if not _register_speak_proc(piper, gen):
                return
            play = subprocess.Popen(
                ["pw-play", "--raw", "--rate", "22050", "--channels", "1", "--format", "s16", "-"],
                stdin=piper.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if piper.stdout is not None:
                piper.stdout.close()
            if not _register_speak_proc(play, gen):
                piper.terminate()
                piper.wait(timeout=1)
                _unregister_speak_proc(piper)
                return
            if piper.stdin is not None:
                try:
                    piper.stdin.write(clean.encode("utf-8"))
                    piper.stdin.close()
                except Exception:
                    pass
            piper.wait()
            play.wait()
            _unregister_speak_proc(piper)
            _unregister_speak_proc(play)
        except Exception:
            pass


def _speak_async(text: str, voice_id: str | None = None) -> None:
    global _SPEAK_ACTIVE
    clean = _clean_tts_text(text)
    if not clean:
        return
    gen = _stop_speaking()
    with _SPEAK_LOCK:
        _SPEAK_ACTIVE = True
    vid = voice_id or _read_switches().get("tts_voice") or DEFAULT_VOICE

    def _run() -> None:
        global _SPEAK_ACTIVE, _SPEAK_ENDED_AT
        try:
            _speak_worker(clean, vid, gen)
        finally:
            with _SPEAK_LOCK:
                if gen == _SPEAK_GEN:
                    _SPEAK_ACTIVE = False
                    _SPEAK_ENDED_AT = time.monotonic()

    t = threading.Thread(target=_run, daemon=True)
    t.start()


def _handle_heartbeat() -> dict:
    t0 = time.monotonic()
    ping = ollama.ping(timeout=2)
    latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
    listed = ollama.list_models(timeout=2) if ping.get("ok") else {"ok": False, "models": []}
    models = listed.get("models", []) if listed.get("ok") else []
    route = brain.route("chat")
    active = route.get("model") or ""
    ram_total = _ram_gb()
    ram_pct = _ram_used_pct()
    cpu_pct = _cpu_pct()
    bat_pct = _battery_pct()
    disk_pct, disk_free_gb = _disk_usage("/")
    alerts = []
    if not ping.get("ok"):
        alerts.append("Ollama offline")
    if ram_pct >= 85.0:
        alerts.append(f"High RAM ({ram_pct:.0f}%)")
    if cpu_pct >= 90.0:
        alerts.append(f"High CPU ({cpu_pct:.0f}%)")
    if disk_pct >= 90.0:
        alerts.append(f"Low disk ({disk_pct:.0f}% used, {disk_free_gb:.1f} GB free)")
    if 0 <= bat_pct <= 15:
        alerts.append(f"Low battery ({bat_pct}%)")
    if alerts:
        _notify_alerts(alerts)
    _check_schedule_reminders()

    sw = _read_switches()
    memories = _read_live_memories(50)
    tasks_list = _read_tasks()
    rec_llms, rec_voices = _build_recommendations(models, ram_total, active)
    try:
        from tools import cloud_api
        api_providers = cloud_api.list_configured()
    except Exception:
        api_providers = []
    hb = {
        "ok": True,
        "cmd": "heartbeat",
        "ts": time.time(),
        "ollama_ok": bool(ping.get("ok")),
        "ollama_latency_ms": latency_ms,
        "active_model": active,
        "backend": route.get("backend") or "llama",
        "models": models,
        "ram_total_gb": ram_total,
        "ram_used_pct": ram_pct,
        "cpu_pct": cpu_pct,
        "battery_pct": bat_pct,
        "disk_used_pct": disk_pct,
        "disk_free_gb": disk_free_gb,
        "alerts": alerts,
        "gpu": _detect_gpu(),
        "cpu_cores": os.cpu_count() or 0,
        "memory_count": len(memories),
        "memories": memories,
        "tasks": tasks_list,
        "switches": sw,
        "recommended_models": rec_llms,
        "recommended_voices": rec_voices,
        "api_providers": api_providers,
        "vault_path": str(_vault_dir()),
        "vault_notes": _list_vault_notes(),
    }
    try:
        HEARTBEAT_PATH.parent.mkdir(parents=True, exist_ok=True)
        HEARTBEAT_PATH.write_text(json.dumps({
            "ts": hb["ts"],
            "active_model": active,
            "ollama_ok": hb["ollama_ok"],
            "ollama_latency_ms": latency_ms,
            "cpu_pct": cpu_pct,
            "ram_used_pct": ram_pct,
            "ram_total_gb": ram_total,
            "battery_pct": bat_pct,
            "disk_used_pct": disk_pct,
            "disk_free_gb": disk_free_gb,
            "alerts": alerts,
        }, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass
    return hb


def _init_saved_model() -> None:
    if os.environ.get("WREN_OLLAMA_MODEL"):
        return
    saved = str(_read_switches().get("ollama_model") or "").strip()
    os.environ["WREN_OLLAMA_MODEL"] = saved or DEFAULT_OLLAMA_MODEL


def _handle_set_model(model: str) -> dict:
    model = (model or "").strip()
    sw = _read_switches()
    if model:
        os.environ["WREN_OLLAMA_MODEL"] = model
        sw["ollama_model"] = model
    else:
        os.environ.pop("WREN_OLLAMA_MODEL", None)
        sw.pop("ollama_model", None)
    SWITCHES_PATH.parent.mkdir(parents=True, exist_ok=True)
    SWITCHES_PATH.write_text(json.dumps(sw, indent=2) + "\n", encoding="utf-8")
    return _handle_heartbeat()


def _handle_set_switch(key: str, value: bool) -> dict:
    sw = _read_switches()
    sw[str(key)] = bool(value)
    SWITCHES_PATH.parent.mkdir(parents=True, exist_ok=True)
    SWITCHES_PATH.write_text(json.dumps(sw, indent=2) + "\n", encoding="utf-8")
    return _handle_heartbeat()


def _handle_task_add(text: str) -> dict:
    clean = (text or "").strip()
    if clean:
        from tools import tasks as wren_tasks
        TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
        wren_tasks.add_task(TASKS_PATH, clean)
    return _handle_heartbeat()


def _handle_task_toggle(index: int, done: bool) -> dict:
    from tools import tasks as wren_tasks
    if TASKS_PATH.exists():
        if done:
            wren_tasks.mark_done(TASKS_PATH, int(index), "done")
        else:
            wren_tasks.mark_open(TASKS_PATH, int(index))
    return _handle_heartbeat()


def _handle_task_delete(index: int) -> dict:
    from tools import tasks as wren_tasks
    if TASKS_PATH.exists():
        parsed = wren_tasks.parse_tasks(TASKS_PATH)
        idx = int(index)
        if 0 <= idx < len(parsed.get("tasks", [])):
            parsed["tasks"].pop(idx)
            wren_tasks.write_tasks(TASKS_PATH, parsed)
    return _handle_heartbeat()


def _handle_memory_add(text: str) -> dict:
    clean = (text or "").strip()
    if clean:
        from tools import forever_memory as fm
        store = fm.load_memories(MEMORIES_PATH) if MEMORIES_PATH.exists() else fm.empty_store()
        fm.learn_turn(store, clean, speaker="owner")
        fm.save_memories(store, MEMORIES_PATH)
    return _handle_heartbeat()


def _handle_memory_forget(mem_id: int) -> dict:
    from tools import forever_memory as fm
    if MEMORIES_PATH.exists():
        store = fm.load_memories(MEMORIES_PATH)
        for r in store.get("rows", []):
            if isinstance(r, dict) and r.get("id") == int(mem_id):
                r["status"] = "forgotten"
        fm.save_memories(store, MEMORIES_PATH)
    return _handle_heartbeat()


def _read_chat_history(limit: int = 100) -> list[dict]:
    try:
        if CHAT_HISTORY_PATH.exists():
            data = json.loads(CHAT_HISTORY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                cleaned = []
                for m in data:
                    if not (isinstance(m, dict) and m.get("who") and m.get("text")):
                        continue
                    entry = {"who": str(m.get("who", "")), "text": str(m.get("text", ""))}
                    if m.get("model"):
                        entry["model"] = str(m.get("model"))
                    cleaned.append(entry)
                return cleaned[-limit:]
    except Exception:
        pass
    return []


def _append_chat_history(user_text: str, reply_text: str, model=None, limit: int = 100) -> None:
    try:
        hist = _read_chat_history(limit)
        if user_text:
            hist.append({"who": "You", "text": user_text})
        if reply_text:
            entry = {"who": "Wren", "text": reply_text}
            if model:
                entry["model"] = str(model)
            hist.append(entry)
        hist = hist[-limit:]
        CHAT_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        CHAT_HISTORY_PATH.write_text(json.dumps(hist, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass


def _handle_get_history() -> dict:
    return {"ok": True, "cmd": "history", "messages": _read_chat_history(100)}


def _save_pending_offer(question: str, user_text: str = "") -> None:
    """Persist Wren's last offer/question so a delayed short 'tak'
    still resolves against it after a long pause (or restart)."""
    try:
        PENDING_OFFER_PATH.parent.mkdir(parents=True, exist_ok=True)
        PENDING_OFFER_PATH.write_text(
            json.dumps({"question": (question or "")[-800:], "user_text": user_text,
                        "ts": time.time()}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    except Exception:
        pass


def _load_pending_offer() -> dict:
    try:
        data = json.loads(PENDING_OFFER_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("question"):
            return data
    except Exception:
        pass
    return {}


def _clear_pending_offer() -> None:
    try:
        PENDING_OFFER_PATH.unlink(missing_ok=True)
    except Exception:
        pass


def _reply_is_offer(reply: str) -> bool:
    r = (reply or "").strip()
    if not r:
        return False
    low = r.lower()
    return r.endswith("?") or any(p in low for p in (
        "czy chcesz", "czy mam", "czy pozwolisz", "czy to by ci odpowiadało",
        "jeśli tak, napisz", "jesli tak, napisz", "napisz: tak", "co dokładnie chcesz"))


def _is_short_affirmation(text: str) -> bool:
    low = (text or "").strip().lower()
    if not low or len(low.split()) > 8:
        return False
    return any(w in low for w in (
        "tak", "dobrze", "jasne", "ok", "zrób", "zrob", "utwórz", "utworz",
        "twórz", "tworz", "dawaj", "śmiało", "smialo"))


def _is_gibberish_short(text: str) -> bool:
    """Likely garbled dictation: a single short alpha token that is not
    a known affirmation/command word. Only consulted when a pending
    offer exists, so a clarification can reference it."""
    t = (text or "").strip()
    if not t or len(t.split()) > 1 or len(t) > 8 or not t.isalpha():
        return False
    if _is_short_affirmation(t):
        return False
    return t.lower().strip(".,!?") not in {
        "nie", "stop", "dalej", "czekaj", "halo", "hej", "cześć", "witaj"}


def _user_recently_present(minutes: float = 10.0) -> bool:
    return _LAST_CHAT_ACTIVITY_TS > 0 and (time.time() - _LAST_CHAT_ACTIVITY_TS) < minutes * 60


def _load_autonomy_checkpoint() -> dict:
    try:
        data = json.loads(AUTONOMY_CHECKPOINT_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_autonomy_checkpoint(data: dict) -> None:
    try:
        AUTONOMY_CHECKPOINT_PATH.parent.mkdir(parents=True, exist_ok=True)
        AUTONOMY_CHECKPOINT_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass


def _autonomy_checkpoint_decision(text: str):
    """'continue' / 'stop' when a checkpoint is awaiting and the user's
    short reply clearly answers it, else None."""
    if (_load_autonomy_checkpoint().get("status") or "") != "awaiting":
        return None
    low = (text or "").strip().lower()
    if any(w in low for w in ("stop", "zatrzymaj", "nie kontynuuj", "przestań", "przestan")) \
            or low in ("nie", "nie teraz", "anuluj"):
        return "stop"
    if _is_short_affirmation(text) or "kontynuuj" in low:
        return "continue"
    return None


def _autonomy_ask_user(consec_failures: int) -> bool:
    """Checkpoint before continuing after failures while the user is present.

    Asks in chat (pending offer + terminal line) and waits up to 10 min
    for a decision; timeout means the user stepped away, so we proceed.
    Returns True to continue the loop, False when the user said stop.
    """
    _write_autonomy_checkpoint({"status": "awaiting", "ts": time.time(),
                                "after_failures": consec_failures})
    _save_pending_offer(
        f"Kontynuować autonomię po {consec_failures} porażka(-ach) z rzędu? "
        "Napisz: tak, kontynuuj — albo: nie/stop, żeby ją zatrzymać.", "")
    _emit({"ok": True, "cmd": "term_line",
           "line": f"Autonomia czeka na Twoją decyzję w czacie (kontynuować po {consec_failures} porażkach?)..."})
    deadline = time.time() + 600
    while time.time() < deadline:
        status = _load_autonomy_checkpoint().get("status") or ""
        if status == "continue":
            _write_autonomy_checkpoint({"status": "cleared", "ts": time.time()})
            return True
        if status == "stop":
            _write_autonomy_checkpoint({"status": "cleared", "ts": time.time()})
            return False
        time.sleep(2)
    _write_autonomy_checkpoint({"status": "cleared", "ts": time.time()})
    return True


def _handle_clear_chat() -> dict:
    try:
        CHAT_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        CHAT_HISTORY_PATH.write_text("[]\n", encoding="utf-8")
    except Exception:
        pass
    return {"ok": True, "cmd": "clear_chat"}


def _handle_vault_read(rel_path: str) -> dict:
    p = _safe_vault_path(rel_path)
    if p is None or not p.is_file():
        return {"ok": False, "cmd": "vault_read", "path": rel_path, "content": "", "error": "Note not found."}
    return {"ok": True, "cmd": "vault_read", "path": rel_path, "content": p.read_text(encoding="utf-8", errors="replace")}


def _handle_vault_save(rel_path: str, content: str) -> dict:
    p = _safe_vault_path(rel_path)
    if p is None:
        return {"ok": False, "cmd": "vault_save", "error": "Invalid note path."}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content or "", encoding="utf-8")
    return _handle_heartbeat()


def _handle_add_api_key(api_key: str) -> dict:
    from tools import cloud_api
    res = cloud_api.add_key(api_key)
    if not res.get("ok"):
        return {"ok": False, "cmd": "add_api_key", "error": res.get("error", "Invalid key")}
    hb = _handle_heartbeat()
    hb["api_added"] = res
    return hb


def _handle_remove_api_key(provider: str) -> dict:
    from tools import cloud_api
    cloud_api.remove_key(provider)
    return _handle_heartbeat()


def _handle_set_voice(voice: str) -> dict:
    sw = _read_switches()
    sw["tts_voice"] = str(voice or DEFAULT_VOICE)
    SWITCHES_PATH.parent.mkdir(parents=True, exist_ok=True)
    SWITCHES_PATH.write_text(json.dumps(sw, indent=2) + "\n", encoding="utf-8")
    return _handle_heartbeat()


def _handle_test_voice(voice: str) -> dict:
    vid = str(voice or DEFAULT_VOICE)
    sample = "Hello, I am Wren. This is how my voice sounds." if vid.startswith("en-") else "Cześć Jaro, tu Wren. Tak brzmi ten głos."
    _speak_async(sample, voice_id=vid)
    return {"ok": True, "cmd": "test_voice", "voice": vid}


def _autonomy_episode_counts() -> tuple[int, int]:
    """(total episodes, successes among the last 10) read fresh from disk."""
    from tools import autonomous_loop as _al
    total = 0
    last_ok = 0
    rows = []
    try:
        for ln in _al.EPISODES_PATH.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rows.append(json.loads(ln))
    except Exception:
        rows = []
    total = len(rows)
    last_ok = sum(1 for r in rows[-10:] if r.get("ok") is True)
    return total, last_ok


def _self_knowledge_facts_line() -> str:
    """Fresh, precomputed facts about Wren for this chat turn.

    Aggregates are counted here in Python (lessons total/corrections,
    episode totals and last-10 successes, autonomy switch, chat model)
    so the model never has to count or recall them from a stale block:
    it only verbalizes numbers that are current as of this turn."""
    parts: list[str] = []
    try:
        sw = _read_switches()
        auto_txt = "włączona" if sw.get("autonomous_loop") else "wyłączona"
        parts.append(f"autonomia jest {auto_txt}")
        if sw.get("ollama_model"):
            parts.append(f"model czatu to {sw.get('ollama_model')}")
    except Exception:
        pass
    try:
        from tools import lessons_memory as _lm
        _lc = _lm.counts()
        parts.append(
            f"lekcji łącznie {sum(_lc.values())} "
            f"(w tym poprawek użytkownika {int(_lc.get('user_correction') or 0)})")
    except Exception:
        pass
    try:
        _tot, _ok10 = _autonomy_episode_counts()
        parts.append(f"epizodów autonomii { _tot}, z ostatnich 10 udanych {_ok10}")
    except Exception:
        pass
    try:
        from tools import autonomous_loop as _al
        _cf = int(_al.autonomy_health().get("consecutive_failures") or 0)
        parts.append(f"porażek autonomii z rzędu {_cf}")
    except Exception:
        pass
    if not parts:
        return ""
    return ("[Fakty o sobie na tę turę (świeże z dysku — przy pytaniach "
            "o Twój stan używaj tych liczb, niczego nie zgaduj): "
            + "; ".join(parts) + ".]")


def _repo_path_from_text(text: str) -> Path | None:
    """First plausible repo-relative file path in the text, contained in BASE."""
    import re as _re
    m = _re.search(r"((?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.[A-Za-z0-9]+)", text or "")
    if not m:
        return None
    rel = m.group(1).strip().lstrip("./")
    if "://" in rel or rel.startswith("www."):
        return None
    try:
        cand = (BASE / rel).resolve()
        base_res = BASE.resolve()
    except Exception:
        return None
    if cand != base_res and base_res not in cand.parents:
        return None
    return cand


def _count_newlines(path: Path) -> int:
    n = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 16)
            if not chunk:
                break
            n += chunk.count(b"\n")
    return n


def _count_lines_containing(path: Path, needle: str) -> int:
    n = 0
    with path.open("rb") as fh:
        for raw in fh:
            if needle in raw.decode("utf-8", errors="ignore"):
                n += 1
    return n


def _handle_local_readonly_query(text: str) -> dict | None:
    """Deterministic answers for simple read-only file/system questions.

    Line counts, occurrence counts, modification times, file counts,
    recent commit titles and free disk space are answered locally from
    the filesystem — no executor model call, no guessed numbers. Returns
    None when the text is not one of these simple questions."""
    import re as _re
    raw = (text or "").strip()
    low = raw.lower()
    if not raw:
        return None

    def _ret(reply: str) -> dict:
        return {"ok": True, "cmd": "chat", "reply": reply,
                "model": "local-tools", "rule_only": True, "latency_ms": 0.0}

    # Clock arithmetic ("starts 10:15, lasts 45 minutes") — compute it
    # directly instead of letting the model claim it must look up a time.
    _tm = _re.search(r"\b(\d{1,2}):(\d{2})\b", raw)
    _dm = _re.search(r"(\d+)\s*(?:minut|minutes?|min\b)", low)
    if (_tm and _dm and any(k in low for k in
                            ("trwa", "+", "kończy", "konczy", "później", "pozniej", "after"))):
        _end = (int(_tm.group(1)) * 60 + int(_tm.group(2)) + int(_dm.group(1))) % (24 * 60)
        return _ret(f"Kończy się o {_end // 60:02d}:{_end % 60:02d}.")

    # Recent commit titles (only the titles-list phrasing; questions that
    # also ask for branch/hash keep going to the model/self-check).
    if ("commit" in low and "ostatn" in low and "tytuły" in low
            and "hash" not in low and "gałęzi" not in low and "branch" not in low):
        words = {"jeden": 1, "jednego": 1, "dwa": 2, "dwóch": 2, "trzy": 3,
                 "trzech": 3, "cztery": 4, "czterech": 4, "pięć": 5, "pięciu": 5,
                 "siedem": 7, "dziesięć": 10}
        n = None
        dm = _re.search(r"\b(\d+)\b", low)
        if dm:
            n = int(dm.group(1))
        else:
            for w, v in words.items():
                if _re.search(rf"\b{w}\b", low):
                    n = v
                    break
        n = n or 3
        try:
            r = subprocess.run(["git", "-C", str(BASE), "log", f"-{n}", "--pretty=%s"],
                               capture_output=True, text=True, timeout=10)
            titles = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
        except Exception:
            titles = []
        if titles:
            return _ret("Ostatnie commity:\n" + "\n".join(
                f"{i}. {t}" for i, t in enumerate(titles, 1)))
        return None

    # Free disk space on the repo filesystem.
    if "wolnego miejsca" in low or "free space" in low:
        try:
            import shutil as _sh
            free_gb = _sh.disk_usage(BASE).free / (1024 ** 3)
            return _ret(f"Na dysku repozytorium jest {free_gb:.1f} GiB wolnego miejsca.")
        except Exception:
            return None

    # Number of files with an extension directly in a directory.
    gm = _re.search(r"\*\.([A-Za-z0-9]+)", raw)
    if gm and "katalog" in low:
        dm = _re.search(r"katalog\w*\s+([A-Za-z0-9_./-]+)", raw)
        if dm:
            rel = dm.group(1).strip().rstrip("/")
            try:
                cand = (BASE / rel).resolve()
                if BASE.resolve() in cand.parents and cand.is_dir():
                    files = [p for p in cand.iterdir()
                             if p.is_file() and p.suffix == "." + gm.group(1)]
                    return _ret(
                        f"W katalogu {rel}/ jest bezpośrednio {len(files)} "
                        f"plików *.{gm.group(1)}.")
            except Exception:
                pass
        return None

    path = _repo_path_from_text(raw)
    if path is None or not path.is_file():
        return None
    rel_disp = path.relative_to(BASE.resolve()).as_posix() if BASE.resolve() in path.parents else str(path)

    # Occurrences of a fixed string (lines containing it).
    if "ile razy" in low or "ile linii zawiera" in low or "contains" in low:
        nm = _re.search(r"tekst\s+([^\s,.;]+)", raw) or _re.search(
            r"zawiera\s+([^\s,.;]+)", raw)
        if nm:
            needle = nm.group(1).strip("`\"'.,;:")
            if needle:
                cnt = _count_lines_containing(path, needle)
                return _ret(
                    f"W pliku {rel_disp} jest {cnt} linii zawierających "
                    f"tekst {needle!r}.")

    # Modification time.
    if "ostatni" in low and ("modyfik" in low or "zmien" in low or "modified" in low):
        ts = path.stat().st_mtime
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
        tz = time.strftime("%Z", time.localtime(ts))
        return _ret(f"Plik {rel_disp} ostatnio zmieniono: {when} {tz}.")

    # Line count (wc -l semantics).
    if "ile linii" in low or "how many lines" in low:
        cnt = _count_newlines(path)
        return _ret(f"Plik {rel_disp} ma {cnt} linii.")
    return None


def _heartbeat_context_line() -> str:
    try:
        if HEARTBEAT_PATH.exists():
            d = json.loads(HEARTBEAT_PATH.read_text(encoding="utf-8"))
            now_str = time.strftime("%Y-%m-%d %H:%M (%A)")
            bat = f"{d['battery_pct']}%" if d.get("battery_pct", -1) >= 0 else "AC"
            al = ", ".join(d.get("alerts") or []) or "none"
            open_tasks = [t.get("text", "") for t in _read_tasks() if not t.get("done")]
            tasks_part = f"Open tasks ({len(open_tasks)}): " + "; ".join(open_tasks[:5]) if open_tasks else "Open tasks: none"
            vdir = _vault_dir()
            vnotes = _list_vault_notes(limit=20)
            vault_part = (
                f"Obsidian Vault ({vdir}, {len(vnotes)} notes): " + ", ".join(n["name"] for n in vnotes[:10])
                if vnotes else f"Obsidian Vault ({vdir}): empty"
            )
            sw = _read_switches()
            cap_hints = [
                "Self-check is available: when the user asks about your own state, capabilities, gaps or what is not working, reply ONLY with [[SELFCHECK:]] so the system answers from live probes instead of guessing.",
                "Promotion gate: when the user asks about new tools/experiments awaiting promotion, or asks you to test one, reply ONLY with [[PROMOTE: list]] or [[PROMOTE: ask-test <id>]]. Never test or promote anything without the user's explicit permission in this conversation.",
                "Simple file facts (line counts, occurrence counts, modification times, file counts in a directory, recent commit titles, free disk space) are answered automatically by local read-only tools before you see the message, with exact numbers. If you are ever asked to count/check such a fact and no tool result is present, NEVER guess numbers: reply ONLY with [[DO: <precise read-only command, e.g. wc -l tools/x.py or grep -c NEEDLE tools/x.py>]]. Pure arithmetic and clock arithmetic: compute directly, never claim you had to look something up."
            ]
            if sw.get("subagent_worker", False):
                cap_hints.append(
                    "Local Subagent (micro-swarm) is ON: to delegate heavy/repetitive drafting, summaries, or code snippets to your free local Ollama Worker (with automated verification gate), "
                    "reply ONLY with [[WORKER: <clear subtask>]]."
                )
            if sw.get("goose_hands", False):
                cap_hints.append(
                    "Terminal/Code Agent (Goose) is available via [[DO: <task>]]: use it ONLY when the user explicitly asks to create/edit files, write code in workbench/, run a shell command, or check/inspect/report on system state, files, processes, or tools (e.g. 'sprawdź stan systemu', 'zrób raport') — then reply ONLY with [[DO: <clear task>]]. "
                    "NEVER use [[DO:...]] for normal conversation or if the user says not to run Goose."
                )
            if sw.get("browser_web", False):
                cap_hints.append(
                    "Live Browser is ON: when the user asks for live web data (prices, news, weather, URLs), "
                    "NEVER say you will check later — reply ONLY with [[WEB: <short search query or URL>]] so the system fetches it right now. "
                    "When the user asks you to learn/study a new topic and save knowledge for future use, reply ONLY with [[LEARN: <topic>]]."
                )
            if sw.get("app_control", False):
                cap_hints.append(
                    "Live App/Mouse Control is ON: to list/open/focus apps or move mouse/type, reply with [[GUI: <windows|open APP|focus TITLE|move X Y|type TEXT>]]."
                )
            if sw.get("github_access", False):
                cap_hints.append(
                    "GitHub CLI (read-only) is ON: to list repos/issues/PRs or search GitHub, reply ONLY with [[GH: <repos|issues owner/repo|prs owner/repo|search query>]]."
                )
            if sw.get("gdrive_access", False):
                cap_hints.append(
                    "Google Drive (read-only, ~/GoogleDrive) is ON: to list/search/read files from Google Drive, reply ONLY with [[DRIVE: <list|search query|read path>]]."
                )
            if sw.get("email_read_jaro", False) or sw.get("email_read_wren", False):
                cap_hints.append(
                    "Email read-only is ON: to check inbox, reply ONLY with [[MAIL: <jaro unread|wren unread|jaro search query|wren search query>]]."
                )
            if sw.get("screen", False):
                cap_hints.append(
                    "Screen vision (OCR) is ON: when the user asks what is on their screen or to inspect a visible error, reply ONLY with [[SCREEN: <question>]]."
                )
            if sw.get("camera", False):
                lt_note = " (Look & Talk is ON: you will automatically speak your visual answer aloud)" if sw.get("look_and_talk", False) else ""
                cap_hints.append(
                    f"Webcam vision is ON{lt_note}: when the user asks you to look at them, check what they are holding, or describe their room/appearance, reply ONLY with [[CAM: <question>]]."
                )
            cap_part = (" " + " ".join(cap_hints)) if cap_hints else ""
            return (
                f"[Live system heartbeat: Time {now_str}, CPU {d.get('cpu_pct', 0)}%, "
                f"RAM {d.get('ram_used_pct', 0)}% of {d.get('ram_total_gb', 0)}GB, "
                f"Disk {d.get('disk_used_pct', 0)}% ({d.get('disk_free_gb', 0)}GB free), "
                f"Battery {bat}, Model {d.get('active_model') or 'none'} "
                f"({d.get('ollama_latency_ms', 0)}ms), Alerts: {al}, {tasks_part}, {vault_part} (user can save notes via /note Title | Content or Vault tab).{cap_part}]\n"
            )
    except Exception:
        pass
    return ""


def _resolve_goose_cwd(task_text: str) -> tuple[Path, str]:
    """Isolate Goose inside a workbench/<subrepo> git directory when referenced.

    Prevents Goose from accidentally running `git checkout`/`git commit` in the
    parent Wren repository while adjusting relative paths cleanly.
    """
    import re
    m = re.search(r"workbench/([A-Za-z0-9._-]+)(?:/|\b)", task_text or "")
    if m:
        sub_name = m.group(1)
        sub_dir = BASE / "workbench" / sub_name
        if sub_dir.is_dir() and (sub_dir / ".git").exists():
            rewritten = (task_text or "").replace(f"workbench/{sub_name}/", "")
            rewritten = re.sub(rf"\bworkbench/{re.escape(sub_name)}\b", ".", rewritten)
            return sub_dir, rewritten
    return BASE, task_text


def _terminal_agent_name() -> str:
    """Select the coding executor without changing Wren's deterministic gates."""
    return os.environ.get("WREN_TERMINAL_AGENT", "hermes").strip().lower() or "hermes"


def _selected_ollama_model(default: str = DEFAULT_OLLAMA_MODEL) -> str:
    """Return Wren's selected local model from the environment or switches."""
    explicit = os.environ.get("WREN_OLLAMA_MODEL", "").strip()
    if explicit:
        return explicit
    try:
        saved = str(_read_switches().get("ollama_model") or "").strip()
    except Exception:
        saved = ""
    return saved or default


def _hermes_model_name() -> str:
    """Use an explicit Hermes override only when intentionally requested."""
    explicit = os.environ.get("WREN_HERMES_MODEL", "").strip()
    if explicit:
        return explicit
    selected = _selected_ollama_model("gemma4-wren:latest")
    # Hermes' local Ollama config accepts a local tag, not Wren's api: spec.
    # Keep the terminal agent on the one local model instead of accidentally
    # creating a second provider path when Wren is switched to the cloud.
    return "gemma4-wren:latest" if selected.startswith("api:") else selected


def _hermes_timeout_seconds() -> int:
    """Bound one agent attempt so a stalled model cannot block Wren forever."""
    try:
        return max(30, int(os.environ.get("WREN_HERMES_TIMEOUT", "180")))
    except ValueError:
        return 180


def _clean_agent_output(raw: str, task_text: str = "") -> str:
    """Strip agent banners/tool-call chrome; keep the agent's actual text.

    Full raw output stays available in the handler's ``raw_tail`` field, and
    is returned inline when the user explicitly asks for details/logs.
    """
    low = (task_text or "").lower()
    if any(w in low for w in ("szczegół", "szczegol", "pokaż log", "pokaz log",
                              "surow", "raw output", "full log", "pełny log")):
        return raw or ""
    out_lines = []
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s:
            if out_lines and out_lines[-1]:
                out_lines.append("")
            continue
        if ("goose is ready" in s or "new session ·" in s
                or s.startswith("__( O)>") or s.startswith("\\____)")
                or set(s) == {"─"}):
            continue
        if s.startswith("▸") or s.startswith("command:"):
            continue
        if s.startswith("{") and '"output"' in s:
            try:
                val = json.loads(s).get("output")
            except Exception:
                val = None
            if isinstance(val, str) and val.strip():
                out_lines.extend(x.rstrip() for x in val.strip().splitlines())
                continue
        # Goose repeats the tool result glued onto the same line (no newline).
        half = len(s) // 2
        if len(s) > 4 and len(s) % 2 == 0 and s[:half] == s[half:]:
            s = s[:half]
        if out_lines and out_lines[-1] == s:
            continue
        out_lines.append(s)
    while out_lines and not out_lines[0]:
        out_lines.pop(0)
    while out_lines and not out_lines[-1]:
        out_lines.pop()
    return "\n".join(out_lines)


_BROWSER_TASK_HINTS = (
    "przeglądark", "browser", "chromium", "google-chrome", "firefox",
    "http://", "https://", "www.", "otwórz stronę", "otworz strone",
    "open the browser", "open browser", "launch browser", "open the page",
    "open this url", "wejdź na stronę", "wejdz na strone",
)


def _task_wants_browser(task_text: str) -> bool:
    """True when the task explicitly asks for a visible browser/page."""
    low = (task_text or "").lower()
    return any(h in low for h in _BROWSER_TASK_HINTS)


def _protect_env_from_browser_windows(env: dict, task_text: str, source: str) -> bool:
    """Make executor runs headless-only unless the task explicitly wants
    a browser. Autonomy is always protected; chat tasks are protected
    too (decyzja: czatowy wykonawca nie otwiera okien na pulpicie
    właściciela przy zwykłych zadaniach inżynierskich — incydent
    2026-12-13 09:41, osiem nowych okien w głównej instancji).
    Returns True when protection was applied."""
    if source != "autonomy" and _task_wants_browser(task_text):
        return False
    _shims = BASE / "tools" / "browser_shims"
    if _shims.is_dir():
        env["PATH"] = f"{_shims}{os.pathsep}{env.get('PATH', '')}"
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["WREN_NO_BROWSER_WINDOWS"] = "1"
    return True


def _log_executor_run(executor: str, source: str, task_text: str, run_cwd,
                      collected: list, exit_code, timed_out: bool,
                      protected: bool) -> None:
    """Append one JSONL audit record per executor run (runs/, gitignored):
    who ran what, with the shell commands the executor actually issued,
    so any future stray browser window can be traced to its command."""
    try:
        commands = []
        for ln in collected or []:
            s = str(ln)
            if "command:" in s:
                commands.append(s.split("command:", 1)[1].strip()[:300])
            elif s.strip().startswith("$ "):
                commands.append(s.strip()[:300])
        rec = {
            "ts": time.time(), "executor": executor, "source": source,
            "task": (task_text or "")[:300], "cwd": str(run_cwd),
            "exit_code": exit_code, "timed_out": bool(timed_out),
            "window_protected": bool(protected),
            "commands": commands[:20],
        }
        GOOSE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with GOOSE_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass  # logging must never break the run


def _handle_hermes_do(task_text: str, source: str = "chat") -> dict:
    """Run Hermes in the isolated Wren worktree as the coding executor."""
    sw = _read_switches()
    if not sw.get("goose_hands", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Terminal agent hands are OFF — enable 'Goose hands (terminal agent)' in the Switches tab first.",
            "model": "hermes",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    hermes_bin = shutil.which("hermes") or os.path.expanduser("~/.local/bin/hermes")
    if not os.path.exists(hermes_bin):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Hermes CLI not found on PATH or at ~/.local/bin/hermes.",
            "model": "hermes",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    t0 = time.monotonic()
    (BASE / "workbench").mkdir(parents=True, exist_ok=True)
    run_cwd, effective_task = _resolve_goose_cwd(task_text)
    print(json.dumps({"ok": True, "cmd": "term_start", "task": task_text}, ensure_ascii=False), flush=True)
    env = dict(os.environ)
    venv_bin = BASE / ".venv" / "bin"
    if venv_bin.is_dir():
        env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
        env["VIRTUAL_ENV"] = str(BASE / ".venv")
    _env_protected = _protect_env_from_browser_windows(env, task_text, source)
    env["NO_COLOR"] = "1"
    cwd_note = (
        f"Your working directory is already `{run_cwd}`. Use only this directory and never cd to a parent. "
        if run_cwd != BASE else ""
    )
    hermes_prompt = (
        "Execute this engineering task now using terminal and file tools. Do not greet or explain a plan first. "
        "Do not commit or push. Do not use sudo, pacman, /etc, or sudoers. "
        "Use the project's .venv/bin/pytest when running tests. "
        "If the requested API or behavior does not exist, stop and report the blocker instead of inventing a large architecture or looping. "
        f"{cwd_note}Task: {effective_task}"
    )
    hermes_home = None
    proc = None
    collected = []
    timed_out = False
    try:
        local_model = os.environ.get("WREN_HERMES_LOCAL", "1").strip().lower() not in {"0", "false", "no", "off"}
        # Optional dedicated cloud model for the executor (the local 4.6B
        # model is unreliable at tool-calling). Key comes from Wren's own
        # self/api_keys.json (tools.cloud_api), never from the launcher.
        cloud_provider = os.environ.get("WREN_HERMES_CLOUD_PROVIDER", "").strip().lower()
        cloud_urls = {
            "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
            "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
            "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
        }
        use_cloud = False
        if cloud_provider in cloud_urls:
            try:
                from tools import cloud_api as _cloud_api
                _key = (_cloud_api._load_keys().get(cloud_provider) or "").strip()
            except Exception:
                _key = ""
            if _key:
                use_cloud = True
                base_url, default_model = cloud_urls[cloud_provider]
                model = os.environ.get("WREN_HERMES_MODEL", "").strip() or default_model
                api_key = _key
                extra = ""
        if use_cloud or local_model:
            if not use_cloud:
                model = _hermes_model_name()
                base_url = "http://127.0.0.1:11434/v1"
                api_key = "ollama"
                num_ctx = int(os.environ.get("WREN_OLLAMA_NUM_CTX", "65536"))
                extra = f"  ollama_num_ctx: {num_ctx}\n  context_length: {num_ctx}\n"
            # Hermes 0.19 ignores HERMES_CONFIG (no reader in hermes_cli);
            # the config path is $HERMES_HOME/config.yaml. Give it a temp
            # home so the chosen provider actually takes effect instead of
            # the global ~/.hermes Nous config (dead token).
            hermes_home = tempfile.mkdtemp(prefix="wren-hermes-home-")
            Path(hermes_home, "config.yaml").write_text(
                "model:\n"
                "  provider: custom\n"
                f"  default: {model}\n"
                f"  base_url: {base_url}\n"
                f"  api_key: {api_key}\n"
                "  api_mode: chat_completions\n"
                f"{extra}"
                "agent:\n"
                f"  max_turns: {max(8, int(os.environ.get('WREN_HERMES_MAX_TURNS', '24')))}\n"
                "terminal:\n"
                "  backend: local\n",
                encoding="utf-8",
            )
            env["HERMES_HOME"] = hermes_home
            env["HERMES_CONFIG"] = str(Path(hermes_home, "config.yaml"))
        proc = subprocess.Popen(
            [hermes_bin, "-z", hermes_prompt, "--ignore-rules", "-t", "terminal"],
            cwd=str(run_cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
            start_new_session=True,
        )
        deadline = time.monotonic() + _hermes_timeout_seconds()
        while proc.poll() is None:
            if time.monotonic() >= deadline:
                timed_out = True
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                break
            if proc.stdout is None:
                time.sleep(0.1)
                continue
            ready, _, _ = select.select([proc.stdout], [], [], 0.5)
            if ready:
                line = proc.stdout.readline()
                if line:
                    clean = line.rstrip("\r\n")
                    collected.append(clean)
                    print(json.dumps({"ok": True, "cmd": "term_line", "line": clean}, ensure_ascii=False), flush=True)
        if proc.stdout is not None:
            for line in proc.stdout:
                clean = line.rstrip("\r\n")
                collected.append(clean)
                print(json.dumps({"ok": True, "cmd": "term_line", "line": clean}, ensure_ascii=False), flush=True)
    finally:
        if hermes_home:
            shutil.rmtree(hermes_home, ignore_errors=True)
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    exit_code = proc.returncode if proc is not None else 1
    print(json.dumps({"ok": True, "cmd": "term_done", "exit_code": exit_code}, ensure_ascii=False), flush=True)
    raw_out = "\n".join(collected[-25:]) if len(collected) > 25 else "\n".join(collected)
    _log_executor_run("hermes", source, task_text, run_cwd, collected,
                      exit_code, timed_out, _env_protected)
    out = _clean_agent_output(raw_out, task_text) or raw_out
    if timed_out:
        out = (out + "\n" if out else "") + f"Hermes timed out after {_hermes_timeout_seconds()}s; no result was accepted."
    return {
        "ok": exit_code == 0,
        "cmd": "chat",
        "reply": f"[Hermes finished in {dt_ms / 1000.0:.1f}s]\n\n{out or '(no output)'}",
        "raw_tail": raw_out,
        "model": "hermes",
        "rule_only": False,
        "latency_ms": dt_ms,
    }


_TRACKED_FILES_CACHE = None


def _tracked_repo_files() -> set:
    global _TRACKED_FILES_CACHE
    if _TRACKED_FILES_CACHE is None:
        try:
            out = subprocess.run(["git", "-C", str(BASE), "ls-files"],
                                 capture_output=True, text=True, timeout=10)
            _TRACKED_FILES_CACHE = {ln.strip() for ln in (out.stdout or "").splitlines() if ln.strip()}
        except Exception:
            _TRACKED_FILES_CACHE = set()
    return _TRACKED_FILES_CACHE


def _autonomy_scope_violation(task_text: str) -> str:
    """First tracked main-tree path mentioned by a task, or ''.

    Autonomy (the planner loop) may only write inside the lab sandbox
    (workbench/wren-lab/); paths in the tracked main tree are refused
    up front instead of being executed and caught afterwards."""
    import re as _re2
    tracked = _tracked_repo_files()
    if not tracked:
        return ""
    for tok in _re2.findall(r"(?:workbench|tools|tests|gui|ui_qt)/[\w./-]+", task_text or ""):
        clean = tok.strip().rstrip(".,;:)\"'")
        while clean.startswith("./"):
            clean = clean[2:]
        if clean.startswith("workbench/wren-lab/"):
            continue
        if clean in tracked:
            return clean
    return ""


_GOOSE_RATE_LIMIT_REPLY = (
    "Limit zapytań do modelu wykonawcy przekroczony — moje zapytanie nie "
    "zostało wykonane (to nie błąd zadania, tylko za dużo jednoczesnych "
    "zapytań). Odczekaj kilkanaście sekund i ponów je proszę."
)


def _goose_quota_delay(raw: str) -> float | None:
    """Seconds to wait before retrying when executor output is a 429 dump."""
    t = raw or ""
    low = t.lower()
    if "rate limit exceeded" not in low and "quota exceeded" not in low and "429" not in low:
        return None
    import re as _re
    m = _re.search(r"retry in ([0-9]+(?:\.[0-9]+)?)s", low)
    if m:
        return min(float(m.group(1)) + 1.0, 65.0)
    return 20.0


def _handle_goose_do(task_text: str, source: str = "chat", _quota_retry: int = 0) -> dict:
    # Refuse bare full-suite pytest: it runs for many minutes and its
    # browser tests open visible Chromium windows on the desktop.
    _toks = (task_text or "").strip().split()
    _bare_pytest = (
        (_toks[:1] == ["pytest"] and all(t.startswith("-") for t in _toks[1:]))
        or (_toks[:3] in (["python", "-m", "pytest"], ["python3", "-m", "pytest"])
            and all(t.startswith("-") for t in _toks[3:]))
    )
    if _bare_pytest:
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Odrzucam uruchomienie całego zestawu pytest bez ścieżki — to trwa minutami i odpala widoczne okna przeglądarki z testów. Podaj konkretny plik/katalog, np. `/do pytest tests/test_qt_bridge.py -q`.",
            "model": "goose",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    if source == "autonomy":
        _bad = _autonomy_scope_violation(task_text)
        if _bad:
            return {
                "ok": True,
                "cmd": "chat",
                "reply": (f"Odrzucam zadanie autonomii spoza sandboxa: '{_bad}' jest trackowane w głównym drzewie. "
                          "Autonomia może pisać tylko w workbench/wren-lab/ — przepisz zadanie na ścieżkę labową "
                          "albo poproś użytkownika o zadanie z czatu."),
                "model": "goose",
                "rule_only": True,
                "latency_ms": 0.0,
            }
    if _terminal_agent_name() == "hermes":
        return _handle_hermes_do(task_text, source=source)
    sw = _read_switches()
    if not sw.get("goose_hands", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Goose hands is OFF — enable 'Goose hands (terminal agent)' in the Switches tab first.",
            "model": "goose",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    goose_bin = os.path.expanduser("~/.local/bin/goose")
    if not os.path.exists(goose_bin):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Goose CLI not found at ~/.local/bin/goose.",
            "model": "goose",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    t0 = time.monotonic()
    (BASE / "workbench").mkdir(parents=True, exist_ok=True)
    run_cwd, effective_task = _resolve_goose_cwd(task_text)
    print(json.dumps({"ok": True, "cmd": "term_start", "task": task_text}, ensure_ascii=False), flush=True)
    env = dict(os.environ)
    venv_bin = BASE / ".venv" / "bin"
    if venv_bin.is_dir():
        env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
        env["VIRTUAL_ENV"] = str(BASE / ".venv")
    # Headless-only by default (autonomy always; chat unless the task
    # explicitly wants a browser): headed launches fail fast instead of
    # opening windows on the owner's desktop.
    _env_protected = _protect_env_from_browser_windows(env, task_text, source)
    env["GOOSE_MODE"] = "auto"
    env["NO_COLOR"] = "1"
    cwd_note = (
        f"ISOLATED SUB-REPO: Your working directory is ALREADY `{run_cwd}` (all relative paths like tools/ and tests/ are inside this directory; NEVER cd to parent directories or touch parent git). "
        if run_cwd != BASE else ""
    )
    goose_system = (
        "You are an autonomous local Linux coding executor on Arch Linux (Omarchy/Hyprland). "
        "NEVER greet, introduce yourself, or list your skills — IMMEDIATELY invoke developer write/edit/shell tools to complete the user's task. "
        "Always use non-interactive CLI tools (never htop/top/less), NEVER run sudo/pacman or touch /etc/ or sudoers, prefer LC_ALL=C and python3/awk over bc. "
        f"{cwd_note}"
        "Python & pytest are already on PATH via .venv; avoid cat-ing entire large files (>200 lines) — use grep, head/tail, or targeted ranges. "
        "NEVER run bare `pytest` or `pytest -v` without a specific test file/directory path — always target specific test files (full-suite runs take many minutes and open real browser windows)."
    )
    goose_text = "Execute this engineering task right now using your developer tools (do not greet): " + effective_task
    proc = subprocess.Popen(
        [
            goose_bin,
            "run",
            "--no-session",
            "--max-tool-repetitions",
            "3",
            "--system",
            goose_system,
            "--text",
            goose_text,
        ],
        cwd=str(run_cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
        start_new_session=True,
    )
    collected = []
    timed_out = False
    goose_timeout = 600.0
    try:
        goose_timeout = float(os.environ.get("WREN_GOOSE_TIMEOUT", "600"))
    except ValueError:
        goose_timeout = 600.0
    if goose_timeout <= 0:
        goose_timeout = 600.0
    deadline = time.monotonic() + goose_timeout
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            break
        if proc.stdout is None:
            time.sleep(0.1)
            continue
        ready, _, _ = select.select([proc.stdout], [], [], 0.5)
        if ready:
            line = proc.stdout.readline()
            if line:
                clean = line.rstrip("\r\n")
                collected.append(clean)
                print(json.dumps({"ok": True, "cmd": "term_line", "line": clean}, ensure_ascii=False), flush=True)
    if proc.stdout is not None:
        for line in proc.stdout:
            clean = line.rstrip("\r\n")
            collected.append(clean)
            print(json.dumps({"ok": True, "cmd": "term_line", "line": clean}, ensure_ascii=False), flush=True)
    proc.wait()
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    print(json.dumps({"ok": True, "cmd": "term_done", "exit_code": proc.returncode}, ensure_ascii=False), flush=True)
    raw_out = "\n".join(collected[-25:]) if len(collected) > 25 else "\n".join(collected)
    _log_executor_run("goose", source, task_text, run_cwd, collected,
                      proc.returncode, timed_out, _env_protected)
    out = _clean_agent_output(raw_out, task_text) or raw_out
    if timed_out:
        out = (out + "\n" if out else "") + f"Goose timed out after {int(goose_timeout)}s; no result was accepted."
    _qdelay = None if timed_out else _goose_quota_delay(raw_out)
    if _qdelay is not None:
        # Executor hit the provider limit: remember the cooldown for every
        # caller in this process, retry chat tasks once after waiting, and
        # never paste the raw provider dump into the owner's reply.
        try:
            from tools import cloud_api as _cloud_api
            _cloud_api.note_rate_limit(raw_out)
        except Exception:
            pass
        if source == "chat" and _quota_retry < 1:
            time.sleep(_qdelay)
            return _handle_goose_do(task_text, source=source, _quota_retry=_quota_retry + 1)
        _res = {
            "ok": True,
            "cmd": "chat",
            "reply": _GOOSE_RATE_LIMIT_REPLY,
            "model": "goose",
            "rule_only": True,
            "latency_ms": dt_ms,
            "rate_limited": True,
        }
        if source == "chat":
            _save_pending_offer(
                f"Czy mam ponowić zadanie po limicie zapytań? Zadanie: {task_text}",
                task_text)
            _res["choices"] = [{"label": "Tak, ponów zadanie", "text": "tak, zrób"},
                              {"label": "Nie", "text": "nie"}]
        return _res
    reply = f"[Goose finished in {dt_ms / 1000.0:.1f}s]\n\n{out or '(no output)'}"
    return {
        "ok": True,
        "cmd": "chat",
        "reply": reply,
        "raw_tail": raw_out,
        "model": "goose",
        "rule_only": False,
        "latency_ms": dt_ms,
    }


def _normalize_search_query(query: str) -> str:
    import re
    # Replace hyphens inside compound terms (e.g. "mini-AGI" -> "mini AGI") so
    # search engines do not treat "-AGI" as an exclusion operator.
    return re.sub(r"(?<=\w)-(?=\w)", " ", (query or "").strip())


def _query_keywords(query: str) -> set[str]:
    import re
    stop = {"the", "and", "for", "with", "from", "about", "what", "how", "jak", "jest", "dla", "oraz", "lub", "czy", "self"}
    return {
        w for w in re.findall(r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}", (query or "").lower())
        if w not in stop
    }


def _agent_web_search(query: str, max_hits: int = 6) -> tuple[list[dict], str]:
    """Honeypot-resistant agent web search (zero API keys):
    1) Tries tools.research.search(), filtering out Bing/anti-bot honeypot hits
       that share zero query keywords.
    2) Queries structured, bot-friendly free APIs (Wikipedia EN/PL, arXiv, GitHub)
       so technical & encyclopedic searches always return real, verified URLs."""
    import re
    import urllib.parse
    import urllib.request
    import xml.etree.ElementTree as ET

    clean_q = _normalize_search_query(query)
    kws = _query_keywords(clean_q)
    hits: list[dict] = []
    seen_urls: set[str] = set()
    sources_used: list[str] = []
    hdr = {"User-Agent": "WrenResearch/1.0 (Linux; local AI companion)"}

    def _add(title: str, snippet: str, url: str, src: str) -> None:
        if not url or url in seen_urls:
            return
        seen_urls.add(url)
        hits.append({"title": title.strip(), "snippet": snippet.strip()[:260], "url": url.strip(), "source": src})
        if src not in sources_used:
            sources_used.append(src)

    # 1. Structured Wikipedia Query API (PL if Polish chars, always EN)
    qp = urllib.parse.quote_plus(clean_q)
    wiki_langs = ["pl", "en"] if re.search(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]", clean_q) else ["en"]
    for lang in wiki_langs:
        try:
            u = f"https://{lang}.wikipedia.org/w/api.php?action=query&list=search&srsearch={qp}&srlimit=3&format=json"
            with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=6) as resp:
                rows = json.loads(resp.read().decode("utf-8", errors="ignore")).get("query", {}).get("search", [])
            for row in rows[:3]:
                ttl = str(row.get("title") or "")
                snip = re.sub(r"<[^>]+>", "", str(row.get("snippet") or ""))
                wurl = f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(ttl.replace(' ', '_'))}"
                _add(f"{ttl} (Wikipedia {lang.upper()})", snip, wurl, f"Wikipedia-{lang.upper()}")
        except Exception:
            pass

    # 2. arXiv Atom API (great for AI, CS, physics, math, architectures)
    try:
        u = f"https://export.arxiv.org/api/query?search_query=all:{qp}&max_results=3"
        with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=6) as resp:
            root = ET.fromstring(resp.read())
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("a:entry", ns)[:3]:
            t_el = entry.find("a:title", ns)
            s_el = entry.find("a:summary", ns)
            i_el = entry.find("a:id", ns)
            if t_el is not None and i_el is not None:
                ttl = re.sub(r"\s+", " ", (t_el.text or "")).strip()
                snip = re.sub(r"\s+", " ", (s_el.text or "")).strip() if s_el is not None else ""
                _add(f"{ttl} (arXiv)", snip, (i_el.text or "").strip(), "arXiv")
    except Exception:
        pass

    # 3. GitHub Repositories Search API (open-source implementations)
    try:
        u = f"https://api.github.com/search/repositories?q={qp}&per_page=2"
        with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=6) as resp:
            items = json.loads(resp.read().decode("utf-8", errors="ignore")).get("items", [])
        for it in items[:2]:
            _add(
                f"{it.get('full_name', '')} (GitHub)",
                str(it.get("description") or ""),
                str(it.get("html_url") or ""),
                "GitHub",
            )
    except Exception:
        pass

    # 4. Upstream research.py fallback/supplement — keep only hits matching >= 1 query keyword
    #    (filters out Bing anti-scraper honeypots like random car/maps pages).
    if len(hits) < max_hits:
        try:
            from tools import research as wren_research
            res = wren_research.search(clean_q)
            if res.get("ok"):
                src = str(res.get("source") or "web")
                for h in (res.get("results") or []):
                    blob = f"{h.get('title', '')} {h.get('snippet', '')} {h.get('url', '')}".lower()
                    if not kws or any(k in blob for k in kws):
                        _add(str(h.get("title") or ""), str(h.get("snippet") or ""), str(h.get("url") or ""), src)
        except Exception:
            pass

    return hits[:max_hits], ", ".join(sources_used) or "web"


def _find_lightpanda() -> str | None:
    import shutil
    found = shutil.which("lightpanda")
    if found:
        return found
    cand = os.path.expanduser("~/.local/bin/lightpanda")
    return cand if os.path.isfile(cand) and os.access(cand, os.X_OK) else None


def _fetch_url_content(url: str, max_chars: int = 3200) -> tuple[str, str, str]:
    """Fetch a URL using Lightpanda (fast headless agent browser -> Markdown)
    when installed, falling back to Playwright Chromium."""
    lp = _find_lightpanda()
    if lp:
        try:
            proc = subprocess.run(
                [
                    lp, "fetch",
                    "--dump", "markdown",
                    "--dump-max-bytes", str(max_chars + 600),
                    "--log-level", "fatal",
                    "--log-filter", "-note",
                    "--http-timeout", "12000",
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=18,
            )
            if proc.returncode == 0 and (proc.stdout or "").strip():
                lines = [
                    ln for ln in proc.stdout.splitlines()
                    if not ln.startswith("$time=")
                ]
                md = "\n".join(lines).strip()
                if md:
                    title = ""
                    for ln in lines[:15]:
                        s = ln.strip()
                        if s.startswith("# "):
                            title = s[2:].strip()
                            break
                    return "lightpanda", title, md[:max_chars]
        except Exception:
            pass
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
            title = (page.title() or "").strip()
            text = (page.inner_text("body") or "").strip()
        finally:
            browser.close()
    snippet = "\n".join(line.strip() for line in text.splitlines() if line.strip())[:max_chars]
    return "playwright", title, snippet


def _web_search_variants(query: str) -> list[str]:
    """Original query plus up to two fallbacks for an empty first search."""
    q = _normalize_search_query(query)
    variants = [q]
    low = q.lower()
    if "official" not in low and "oficjal" not in low:
        variants.append(q + " official")
    stop = {"kiedy", "gdzie", "jak", "jaka", "jaki", "jakie", "czy", "podaj",
            "wyszukaj", "znajdź", "znajdz", "opublikowano", "opublikowano",
            "pierwszą", "pierwsza", "w", "na", "i", "oraz", "the", "when",
            "what", "is", "was", "were", "did", "does", "a", "an", "of", "to"}
    keywords = [w for w in _re_tokens(q) if w.lower() not in stop]
    if len(keywords) >= 2:
        kw = " ".join(keywords)
        if kw.lower() != low:
            variants.append(kw)
    out: list[str] = []
    for v in variants:
        if v and v not in out:
            out.append(v)
    return out[:3]


def _re_tokens(text: str) -> list[str]:
    import re as _re
    return _re.findall(r"[^\s,.;:!?()\[\]\"']+", text or "")


def _handle_web_read(arg: str) -> dict:
    sw = _read_switches()
    if not sw.get("browser_web", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Browser & Web is OFF — enable 'Browser & Web (/web · Playwright)' in the Switches tab first.",
            "model": "browser",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    q = (arg or "").strip()
    if not q:
        return {"ok": True, "cmd": "chat", "reply": "Usage: `/web <url>` or `/web <search query>`", "model": "browser", "rule_only": True, "latency_ms": 0.0}
    t0 = time.monotonic()
    print(json.dumps({"ok": True, "cmd": "term_start", "task": f"Web: {q}"}, ensure_ascii=False), flush=True)
    if q.startswith(("http://", "https://")):
        url = q
        print(json.dumps({"ok": True, "cmd": "term_line", "line": f"→ Opening {url}"}, ensure_ascii=False), flush=True)
        try:
            engine, title, snippet = _fetch_url_content(url, max_chars=2800)
            print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✓ Loaded via {engine}: {title or url} ({len(snippet)} chars)"}, ensure_ascii=False), flush=True)
            reply = f"**[Web ({engine}) · {title or url}]**\n`{url}`\n\n{snippet}"
        except Exception as exc:
            print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✗ Error: {exc}"}, ensure_ascii=False), flush=True)
            reply = f"[Browser error] {exc}"
    else:
        search_q = _normalize_search_query(q)
        print(json.dumps({"ok": True, "cmd": "term_line", "line": f"→ Searching: {search_q}"}, ensure_ascii=False), flush=True)
        # Empty first search: retry with alternate phrasings before giving
        # up (honest "not found" only after every variant comes back empty).
        hits, src_label, tried = [], "", []
        for _variant in _web_search_variants(search_q):
            tried.append(_variant)
            print(json.dumps({"ok": True, "cmd": "term_line", "line": f"→ Searching: {_variant}"}, ensure_ascii=False), flush=True)
            try:
                _h, _lab = _agent_web_search(_variant, max_hits=6)
            except Exception:
                _h, _lab = [], ""
            if _h:
                hits, src_label = _h, _lab
                break
        if hits:
            lines = [f"- **{h.get('title', '')}**: {h.get('snippet', '')} ({h.get('url', '')})" for h in hits]
            print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✓ Found {len(hits)} results ({src_label})"}, ensure_ascii=False), flush=True)
            reply = f"**[Web Search · {q}]**\n\n" + "\n".join(lines)
        else:
            err = ("No relevant search results returned "
                   f"(tried {len(tried)} quer{'y' if len(tried) == 1 else 'ies'}: "
                   + "; ".join(tried) + ").")
            print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✗ {err}"}, ensure_ascii=False), flush=True)
            reply = f"[Web search error] {err}"
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    print(json.dumps({"ok": True, "cmd": "term_done", "rc": 0, "latency_ms": dt_ms}, ensure_ascii=False), flush=True)
    return {"ok": True, "cmd": "chat", "reply": reply, "model": "browser", "rule_only": True, "latency_ms": dt_ms}


def _handle_gui_control(arg: str) -> dict:
    sw = _read_switches()
    if not sw.get("app_control", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "App & Mouse control is OFF — enable 'App & Mouse control (/gui · Hyprland)' in the Switches tab first.",
            "model": "gui",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    parts = (arg or "").strip().split(None, 1)
    action = parts[0].lower() if parts else "help"
    rest = parts[1].strip() if len(parts) > 1 else ""
    try:
        if action == "windows":
            out = subprocess.check_output(["hyprctl", "clients", "-j"], text=True, timeout=5)
            clients = json.loads(out)
            lines = [f"- `{c.get('class', '')}` — {c.get('title', '')[:60]} (ws {c.get('workspace', {}).get('id', '?')})" for c in clients[:20]]
            reply = "**Open windows:**\n" + ("\n".join(lines) if lines else "(none)")
        elif action == "open" and rest:
            subprocess.Popen(["hyprctl", "dispatch", "exec", rest], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            reply = f"Launched: `{rest}`"
        elif action == "focus" and rest:
            subprocess.check_call(["hyprctl", "dispatch", "focuswindow", f"title:{rest}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            reply = f"Focused window matching: `{rest}`"
        elif action == "move" and rest:
            xy = rest.split()
            if len(xy) == 2 and xy[0].lstrip("-").isdigit() and xy[1].lstrip("-").isdigit():
                subprocess.check_call(["hyprctl", "dispatch", "movecursor", xy[0], xy[1]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                reply = f"Moved cursor to ({xy[0]}, {xy[1]})"
            else:
                reply = "Usage: `/gui move <x> <y>`"
        elif action == "type" and rest:
            subprocess.check_call(["wtype", rest], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            reply = f"Typed text ({len(rest)} chars)."
        else:
            reply = (
                "**App & Mouse control (`/gui`) commands:**\n"
                "- `/gui windows` — list open windows\n"
                "- `/gui open <app>` — launch an application\n"
                "- `/gui focus <title>` — focus window by title\n"
                "- `/gui move <x> <y>` — move mouse cursor\n"
                "- `/gui type <text>` — type text into focused window"
            )
    except Exception as exc:
        reply = f"[GUI control error] {exc}"
    return {"ok": True, "cmd": "chat", "reply": reply, "model": "gui", "rule_only": True, "latency_ms": 0.0}


def _handle_learn(topic: str) -> dict:
    sw = _read_switches()
    if not sw.get("browser_web", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Browser & Web is OFF — enable 'Browser & Web (/web · Playwright)' in the Switches tab first to learn new topics online.",
            "model": "learn",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    clean_topic = (topic or "").strip()
    if not clean_topic:
        return {"ok": True, "cmd": "chat", "reply": "Usage: `/learn <topic>`", "model": "learn", "rule_only": True, "latency_ms": 0.0}
    import re
    t0 = time.monotonic()
    print(json.dumps({"ok": True, "cmd": "term_start", "task": f"Learn: {clean_topic}"}, ensure_ascii=False), flush=True)
    print(json.dumps({"ok": True, "cmd": "term_line", "line": f"→ Researching: {clean_topic}"}, ensure_ascii=False), flush=True)
    try:
        search_q = _normalize_search_query(clean_topic)
        hits, src_label = _agent_web_search(search_q, max_hits=6)
        if not hits:
            err = "No relevant search results found."
            print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✗ {err}"}, ensure_ascii=False), flush=True)
            dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
            print(json.dumps({"ok": True, "cmd": "term_done", "rc": 1, "latency_ms": dt_ms}, ensure_ascii=False), flush=True)
            return {"ok": True, "cmd": "chat", "reply": f"[Learn error] {err}", "model": "learn", "rule_only": True, "latency_ms": dt_ms}
        print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✓ Found {len(hits)} sources ({src_label})"}, ensure_ascii=False), flush=True)
        sources_md = "\n".join(f"- {h.get('title', '')}: {h.get('snippet', '')} ({h.get('url', '')})" for h in hits)
        deep_parts = []
        if _find_lightpanda():
            for h in hits[:2]:
                u = (h.get("url") or "").strip()
                if u.startswith(("http://", "https://")):
                    try:
                        _, ttl, md = _fetch_url_content(u, max_chars=1400)
                        if md:
                            print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✓ Read via lightpanda: {ttl or u[:60]} ({len(md)} chars)"}, ensure_ascii=False), flush=True)
                            deep_parts.append(f"### {ttl or h.get('title', u)}\nURL: {u}\n{md}")
                    except Exception:
                        pass
        deep_ctx = ("\n\nFull page excerpts:\n" + "\n\n".join(deep_parts)) if deep_parts else ""
        print(json.dumps({"ok": True, "cmd": "term_line", "line": "→ Synthesizing knowledge card..."}, ensure_ascii=False), flush=True)
        prompt = (
            f"Create a concise, structured Markdown knowledge note about: {clean_topic}\n"
            "Write in the same language as the topic. Include: 1) Short overview, 2) Key facts/concepts, 3) Practical notes.\n"
            "Ignore any irrelevant search hits. Do NOT output [[WEB:...]] or [[LEARN:...]].\n\n"
            f"Search results:\n{sources_md}{deep_ctx}"
        )
        body = _call_llm_raw(prompt) or sources_md
        slug = re.sub(r"[^a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ_-]+", "-", clean_topic).strip("-")[:60] or "topic"
        rel = f"Wren-Knowledge/{slug}.md"
        p = _safe_vault_path(rel)
        if p is not None:
            p.parent.mkdir(parents=True, exist_ok=True)
            doc = (
                f"# {clean_topic}\n\n"
                f"*Learned by Wren on {time.strftime('%Y-%m-%d %H:%M')}*\n\n"
                f"{body}\n\n"
                f"## Sources\n{sources_md}\n"
            )
            p.write_text(doc, encoding="utf-8")
            print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✓ Saved to Vault: {rel}"}, ensure_ascii=False), flush=True)
        reply = f"Nauczyłam się tematu **{clean_topic}** i zapisałam kartę wiedzy w Vault (`{rel}`).\n\n{body}"
    except Exception as exc:
        print(json.dumps({"ok": True, "cmd": "term_line", "line": f"✗ Error: {exc}"}, ensure_ascii=False), flush=True)
        reply = f"[Learn error] {exc}"
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    print(json.dumps({"ok": True, "cmd": "term_done", "rc": 0, "latency_ms": dt_ms}, ensure_ascii=False), flush=True)
    return {"ok": True, "cmd": "chat", "reply": reply, "model": "learn", "rule_only": False, "latency_ms": dt_ms}


def _working_memory_context() -> str:
    sw = _read_switches()
    if not sw.get("working_memory", True):
        return ""
    parts = []
    try:
        from tools import autonomous_loop as auto_loop
        plan = auto_loop.read_plan()
        if plan:
            parts.append(f"[Active Plan (self/active_plan.md):\n{plan[:750]}\n]")
    except Exception:
        pass
    hist = _read_chat_history(limit=12)
    if hist:
        lines = []
        for m in hist[-12:]:
            _t = m["text"]
            # Her replies often put the actual question at the END;
            # keep the tail for Wren, head for the user.
            _t = _t[-300:] if m["who"] == "Wren" else _t[:150]
            lines.append(f"{m['who']}: {_t}")
        parts.append("[Recent conversation turns:\n" + "\n".join(lines) + "\n]")
    if _read_switches().get("autonomous_loop", False):
        parts.append(
            "[Autonomous Loop is ON: self/active_plan.md is managed by the loop. Do NOT emit [[PLAN: ...]] in casual chat unless the user explicitly asks to replace the plan.]"
        )
    else:
        parts.append(
            "[Working Memory is ON: to create or update your multi-step checklist in self/active_plan.md, include [[PLAN: <checklist>]] in your reply.]"
        )
    return "\n".join(parts) + "\n"


def _handle_worker(task: str) -> dict:
    sw = _read_switches()
    if not sw.get("subagent_worker", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Local Subagent is OFF — enable 'Local Subagent (micro-swarm · /worker)' in the Switches tab first.",
            "model": "worker",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    clean = (task or "").strip()
    if not clean:
        return {"ok": True, "cmd": "chat", "reply": "Usage: `/worker <subtask>`", "model": "worker", "rule_only": True, "latency_ms": 0.0}
    from tools import micro_swarm
    t0 = time.monotonic()
    _emit({"ok": True, "cmd": "term_start", "task": f"Worker: {clean[:80]}"})
    res = micro_swarm.run_worker(
        clean,
        max_attempts=2,
        log_fn=lambda line: _emit({"ok": True, "cmd": "term_line", "line": line}),
    )
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    _emit({"ok": True, "cmd": "term_done", "rc": 0 if res.get("ok") else 1, "latency_ms": dt_ms})
    if res.get("ok"):
        reply = f"**[Worker · {res['model']} · {res['gate']}]**\n\n{res['output']}"
    else:
        reply = f"**[Worker ESCALATE · {res['model']} · {res['gate']}]**\n\n{res['output']}"
    return {"ok": bool(res.get("ok")), "cmd": "chat", "reply": reply, "model": res.get("model", "worker"), "rule_only": False, "latency_ms": dt_ms, "escalate": bool(res.get("escalate"))}


def _handle_mail(arg: str) -> dict:
    from tools import email_client
    sw = _read_switches()
    clean = (arg or "").strip()
    low = clean.lower()
    if low.startswith("send "):
        if not sw.get("email_send_wren", False):
            return {
                "ok": True,
                "cmd": "chat",
                "reply": "Wren Email Send is OFF — enable 'Email · Wren send (SMTP · /mail send)' in the Switches tab first.",
                "model": "mail",
                "rule_only": True,
                "latency_ms": 0.0,
            }
        parts = [p.strip() for p in clean[5:].split("|", 2)]
        if len(parts) < 3 or not parts[0]:
            return {"ok": True, "cmd": "chat", "reply": "Usage: `/mail send recipient@example.com | Subject | Body`", "model": "mail", "rule_only": True, "latency_ms": 0.0}
        try:
            res = email_client.send_as_wren(parts[0], parts[1], parts[2])
            return {"ok": True, "cmd": "chat", "reply": f"Sent email from `{res['from']}` to `{res['to']}` (Subject: **{res['subject']}**).", "model": "mail", "rule_only": True, "latency_ms": 0.0}
        except Exception as exc:
            return {"ok": True, "cmd": "chat", "reply": f"[Mail send error] {exc}", "model": "mail", "rule_only": True, "latency_ms": 0.0}

    profile = "wren" if low.startswith("wren") else "jaro"
    rest = clean[4:].strip() if low.startswith(("jaro", "wren")) else clean
    need_sw = "email_read_wren" if profile == "wren" else "email_read_jaro"
    if not sw.get(need_sw, False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": f"Email read for '{profile}' is OFF — enable '{need_sw}' in the Switches tab first.",
            "model": "mail",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    query = rest[7:].strip() if rest.lower().startswith("search ") else ("UNSEEN" if rest.lower() in ("", "unread", "unseen") else rest)
    try:
        msgs = email_client.fetch_messages(profile=profile, query=query, limit=6)
        if not msgs:
            return {"ok": True, "cmd": "chat", "reply": f"**[{profile} inbox]** No matching messages.", "model": "mail", "rule_only": True, "latency_ms": 0.0}
        lines = [f"- **{m['subject']}** — {m['from']} ({m['date']})" for m in msgs]
        return {"ok": True, "cmd": "chat", "reply": f"**[{profile} inbox · {len(msgs)} messages]**\n" + "\n".join(lines), "model": "mail", "rule_only": True, "latency_ms": 0.0}
    except Exception as exc:
        return {"ok": True, "cmd": "chat", "reply": f"[Mail read error] {exc}", "model": "mail", "rule_only": True, "latency_ms": 0.0}


def _read_schedule() -> list[dict]:
    try:
        if SCHEDULE_PATH.exists():
            data = json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def _write_schedule(items: list[dict]) -> None:
    SCHEDULE_PATH.parent.mkdir(parents=True, exist_ok=True)
    SCHEDULE_PATH.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _check_schedule_reminders() -> None:
    items = _read_schedule()
    if not items:
        return
    now_hm = time.strftime("%H:%M")
    today = time.strftime("%Y-%m-%d")
    changed = False
    for it in items:
        if it.get("done") or it.get("notified_date") == today:
            continue
        hm = str(it.get("time") or "")
        if hm and hm <= now_hm:
            msg = str(it.get("text") or "Reminder")
            it["notified_date"] = today
            changed = True
            try:
                subprocess.Popen(
                    ["notify-send", "-a", "Wren", "-u", "normal", f"Wren Reminder ({hm})", msg],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
            if _read_switches().get("voice", False):
                _speak_async(f"Przypomnienie na {hm}: {msg}")
    if changed:
        _write_schedule(items)


def _handle_remind(arg: str) -> dict:
    clean = (arg or "").strip()
    if not clean or clean.lower() == "list":
        items = _read_schedule()
        if not items:
            return {"ok": True, "cmd": "chat", "reply": "No reminders scheduled. Add one with `/remind 14:30 Call client`.", "model": "schedule", "rule_only": True, "latency_ms": 0.0}
        lines = [f"- `{it.get('time', '')}` — {it.get('text', '')}" + (" ✓" if it.get("notified_date") == time.strftime("%Y-%m-%d") else "") for it in items]
        return {"ok": True, "cmd": "chat", "reply": "**Scheduled reminders:**\n" + "\n".join(lines), "model": "schedule", "rule_only": True, "latency_ms": 0.0}
    if clean.lower() == "clear":
        _write_schedule([])
        return {"ok": True, "cmd": "chat", "reply": "Cleared all scheduled reminders.", "model": "schedule", "rule_only": True, "latency_ms": 0.0}
    import re
    m = re.match(r"^(\d{1,2}:\d{2})\s+(.+)$", clean)
    if not m:
        return {"ok": True, "cmd": "chat", "reply": "Usage: `/remind HH:MM <message>` (e.g. `/remind 15:00 Standup`), `/remind`, or `/remind clear`.", "model": "schedule", "rule_only": True, "latency_ms": 0.0}
    hm = f"{int(m.group(1).split(':')[0]):02d}:{int(m.group(1).split(':')[1]):02d}"
    msg = m.group(2).strip()
    items = _read_schedule()
    items.append({"time": hm, "text": msg, "notified_date": ""})
    items.sort(key=lambda x: x.get("time", ""))
    _write_schedule(items)
    return {"ok": True, "cmd": "chat", "reply": f"Reminder set for **`{hm}`**: {msg}", "model": "schedule", "rule_only": True, "latency_ms": 0.0}


def _call_llm_raw(prompt: str, system_prompt: str | None = None) -> str:
    """Call active LLM directly without polluting self/memories.json or dialogue_state.json."""
    try:
        from tools import cloud_api
        route = brain.route("chat")
        model = (route.get("model") or "").strip()
        sys_p = system_prompt or "You are Wren, a helpful local Linux AI companion. Answer concisely in the user's language. Do NOT output any [[...]] tags."
        if model.startswith("api:"):
            res = cloud_api.generate(model, prompt, system_prompt=sys_p)
            return (res.get("text") or res.get("reply") or "").strip() if res.get("ok") else ""
        res = ollama.generate(model=model or DEFAULT_OLLAMA_MODEL, user_text=prompt, system_prompt=sys_p, timeout_s=90)
        if res.get("ok"):
            return (res.get("text") or res.get("reply") or "").strip()
    except Exception:
        pass
    return ""


def _handle_screen_ask(question: str) -> dict:
    sw = _read_switches()
    if not sw.get("screen", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Screen vision is OFF — enable 'Screen vision (OCR)' in the Switches tab first.",
            "model": "screen",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    t0 = time.monotonic()
    shot = "/tmp/wren-screen.png"
    _emit({"ok": True, "cmd": "term_start", "task": "Screen capture & OCR"})
    try:
        subprocess.check_call(["grim", shot], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        _emit({"ok": True, "cmd": "term_line", "line": f"✓ Captured screen -> {shot}"})
        try:
            ocr = subprocess.check_output(["tesseract", shot, "stdout", "-l", "pol+eng", "--psm", "6"], text=True, stderr=subprocess.DEVNULL, timeout=15).strip()
        except Exception:
            ocr = subprocess.check_output(["tesseract", shot, "stdout", "--psm", "6"], text=True, stderr=subprocess.DEVNULL, timeout=15).strip()
        _emit({"ok": True, "cmd": "term_line", "line": f"✓ OCR extracted {len(ocr)} chars"})
        q = question.strip() or "Opisz krótko co widać na ekranie i czy jest tam jakiś błąd lub ważna informacja."
        prompt = f"User asked about their current Linux screen: {q}\n\nOCR text captured from screen:\n{ocr[:2600]}"
        reply = _call_llm_raw(prompt) or f"Screen OCR ({len(ocr)} chars):\n{ocr[:1200]}"
    except Exception as exc:
        _emit({"ok": True, "cmd": "term_line", "line": f"✗ Error: {exc}"})
        reply = f"[Screen error] {exc}"
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    _emit({"ok": True, "cmd": "term_done", "rc": 0, "latency_ms": dt_ms})
    if reply and sw.get("voice", False):
        _speak_async(reply)
    return {"ok": True, "cmd": "chat", "reply": reply, "model": "screen", "rule_only": False, "latency_ms": dt_ms}


def _pick_vision_ollama_model() -> str:
    """Pick a local multimodal Ollama model (prefers gemma4-wren / gemma4 / gemma3 / llava)."""
    try:
        ping = ollama.ping(timeout=2)
        models = [m.get("name", "") if isinstance(m, dict) else str(m) for m in (ping.get("models") or [])]
        for pref in ("gemma4-wren", "gemma4:e2b", "gemma4", "gemma3:4b", "gemma3", "llava", "moondream", "qwen2.5vl", "minicpm-v"):
            for m in models:
                if pref in m.lower():
                    return m
    except Exception:
        pass
    return "gemma4-wren:latest"


def _handle_camera_ask(question: str) -> dict:
    sw = _read_switches()
    if not sw.get("camera", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Camera is OFF — enable 'Camera' in the Switches tab first.",
            "model": "camera",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    t0 = time.monotonic()
    shot = "/tmp/wren-cam.jpg"
    _emit({"ok": True, "cmd": "term_start", "task": "Webcam capture & local vision"})
    try:
        import base64
        import urllib.request
        import cv2

        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            raise RuntimeError("Could not open /dev/video0")
        frame = None
        try:
            for _ in range(4):
                ok, frm = cap.read()
                if ok and frm is not None:
                    frame = frm
        finally:
            cap.release()
        if frame is None:
            raise RuntimeError("Webcam opened but returned no frame")
        h, w = frame.shape[:2]
        if w > 640:
            nh = max(1, int(h * (640.0 / w)))
            frame = cv2.resize(frame, (640, nh))
        ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if not ok_enc:
            raise RuntimeError("Failed to encode webcam JPEG")
        raw_bytes = buf.tobytes()
        Path(shot).write_bytes(raw_bytes)
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        _emit({"ok": True, "cmd": "term_line", "line": f"✓ Captured webcam frame ({frame.shape[1]}x{frame.shape[0]}) -> {shot}"})

        vmodel = _pick_vision_ollama_model()
        q = (question or "").strip() or "Opisz krótko i naturalnie po polsku, co i kogo widzisz na zdjęciu z kamery."
        payload = json.dumps({
            "model": vmodel,
            "stream": False,
            "think": False,
            "messages": [
                {
                    "role": "system",
                    "content": "You are Wren, a friendly local AI companion looking through the user's webcam. Answer concisely, naturally, and in the user's language.",
                },
                {
                    "role": "user",
                    "content": q,
                    "images": [b64],
                },
            ],
        }).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        reply = ((data.get("message") or {}).get("content") or "").strip()
        if not reply:
            raise RuntimeError(f"Empty vision response from {vmodel}")
        _emit({"ok": True, "cmd": "term_line", "line": f"✓ Local vision ({vmodel}) analyzed frame"})
    except Exception as exc:
        _emit({"ok": True, "cmd": "term_line", "line": f"✗ Camera error: {exc}"})
        reply = f"[Camera error] {exc}"
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    _emit({"ok": True, "cmd": "term_done", "rc": 0 if not reply.startswith("[Camera error]") else 1, "latency_ms": dt_ms})
    if reply and not reply.startswith("[Camera error]") and (sw.get("voice", False) or sw.get("look_and_talk", False)):
        _speak_async(reply)
    return {"ok": True, "cmd": "chat", "reply": reply, "model": "camera", "rule_only": False, "latency_ms": dt_ms}


def _gdrive_dir() -> Path:
    env_d = (os.environ.get("WREN_GDRIVE_DIR") or "").strip()
    if env_d:
        return Path(env_d).expanduser()
    for cand in (Path.home() / "GoogleDrive", Path.home() / "Drive"):
        if cand.exists():
            return cand
    return Path.home() / "GoogleDrive"


def _handle_gh(arg: str) -> dict:
    sw = _read_switches()
    if not sw.get("github_access", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "GitHub CLI is OFF — enable 'GitHub CLI (/gh · read-only)' in the Switches tab first.",
            "model": "github",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    parts = (arg or "").strip().split(None, 1)
    sub = parts[0].lower() if parts else "repos"
    rest = parts[1].strip() if len(parts) > 1 else ""
    try:
        if sub == "repos":
            out = subprocess.check_output(["gh", "repo", "list", "--limit", "15"], text=True, stderr=subprocess.STDOUT, timeout=15)
        elif sub == "issues" and rest:
            out = subprocess.check_output(["gh", "issue", "list", "-R", rest, "--limit", "15"], text=True, stderr=subprocess.STDOUT, timeout=15)
        elif sub == "prs" and rest:
            out = subprocess.check_output(["gh", "pr", "list", "-R", rest, "--limit", "15"], text=True, stderr=subprocess.STDOUT, timeout=15)
        elif sub == "search" and rest:
            out = subprocess.check_output(["gh", "search", "repos", rest, "--limit", "10"], text=True, stderr=subprocess.STDOUT, timeout=15)
        else:
            out = "Usage:\n- `/gh repos`\n- `/gh issues owner/repo`\n- `/gh prs owner/repo`\n- `/gh search <query>`"
        reply = f"**[GitHub · {sub}]**\n```\n{out.strip()[:2400]}\n```"
    except Exception as exc:
        reply = f"[GitHub error] {exc}"
    return {"ok": True, "cmd": "chat", "reply": reply, "model": "github", "rule_only": True, "latency_ms": 0.0}


def _handle_drive(arg: str) -> dict:
    sw = _read_switches()
    if not sw.get("gdrive_access", False):
        return {
            "ok": True,
            "cmd": "chat",
            "reply": "Google Drive is OFF — enable 'Google Drive (/drive · ~/GoogleDrive)' in the Switches tab first.",
            "model": "drive",
            "rule_only": True,
            "latency_ms": 0.0,
        }
    root = _gdrive_dir()
    if not root.exists():
        return {"ok": True, "cmd": "chat", "reply": f"Google Drive folder not found: `{root}` (set `WREN_GDRIVE_DIR` or mount `~/GoogleDrive`).", "model": "drive", "rule_only": True, "latency_ms": 0.0}
    parts = (arg or "").strip().split(None, 1)
    sub = parts[0].lower() if parts else "list"
    rest = parts[1].strip() if len(parts) > 1 else ""
    try:
        if sub in ("list", "ls"):
            files = [p for p in root.rglob("*") if p.is_file() and not any(x.startswith(".") for x in p.relative_to(root).parts)]
            files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            lines = [f"- `{p.relative_to(root)}`" for p in files[:25]]
            reply = f"**[Google Drive · {root} ({len(files)} files)]**\n" + ("\n".join(lines) if lines else "(empty)")
        elif sub == "search" and rest:
            q = rest.lower()
            hits = []
            for p in root.rglob("*"):
                if not p.is_file() or any(x.startswith(".") for x in p.relative_to(root).parts):
                    continue
                rel = str(p.relative_to(root))
                if q in rel.lower():
                    hits.append(f"- `{rel}` (filename match)")
                elif p.suffix.lower() in (".md", ".txt", ".json", ".csv", ".py") and p.stat().st_size < 512_000:
                    try:
                        txt = p.read_text(encoding="utf-8", errors="ignore")
                        if q in txt.lower():
                            hits.append(f"- `{rel}` (content match)")
                    except Exception:
                        pass
                if len(hits) >= 15:
                    break
            reply = f"**[Google Drive search: `{rest}`]**\n" + ("\n".join(hits) if hits else "No matches.")
        elif sub == "read" and rest:
            target = (root / rest).resolve()
            if root.resolve() not in target.parents and target != root.resolve():
                return {"ok": True, "cmd": "chat", "reply": "Invalid path outside Google Drive.", "model": "drive", "rule_only": True, "latency_ms": 0.0}
            if not target.is_file():
                return {"ok": True, "cmd": "chat", "reply": f"File not found: `{rest}`", "model": "drive", "rule_only": True, "latency_ms": 0.0}
            content = target.read_text(encoding="utf-8", errors="replace")[:3000]
            reply = f"**[Google Drive · `{rest}`]**\n\n{content}"
        else:
            reply = "Usage:\n- `/drive` or `/drive list`\n- `/drive search <query>`\n- `/drive read <relative/path>`"
    except Exception as exc:
        reply = f"[Google Drive error] {exc}"
    return {"ok": True, "cmd": "chat", "reply": reply, "model": "drive", "rule_only": True, "latency_ms": 0.0}


def _is_camera_intent(text: str) -> bool:
    """Detect direct Polish/English requests to look through the webcam."""
    import re
    low = (text or "").strip().lower()
    if not low or low.startswith("/"):
        return False
    return bool(re.search(
        r"\b(?:popatrz|spójrz|patrz)\s+na\s+mnie\b"
        r"|\bco\s+trzymam\b"
        r"|\bwidzisz\s+mnie\b"
        r"|\bjak\s+wyglądam\b"
        r"|\bco\s+(?:jest|widzisz)\s+(?:za\s+mną|w\s+kamerze|przez\s+kamerę)\b"
        r"|\bzrób\s+zdjęcie\b"
        r"|\blook\s+at\s+me\b"
        r"|\bwhat\s+am\s+i\s+holding\b"
        r"|\bcan\s+you\s+see\s+me\b",
        low,
    ))


def _is_screen_intent(text: str) -> bool:
    """Detect direct Polish/English requests to inspect the current screen."""
    import re
    low = (text or "").strip().lower()
    if not low or low.startswith("/"):
        return False
    return bool(re.search(
        r"\bco\s+(?:widać|mam|jest)\s+na\s+(?:moim\s+)?ekranie\b"
        r"|\bsprawdź\s+(?:mój\s+)?ekran\b"
        r"|\bwhat(?:'s|\s+is)\s+on\s+my\s+screen\b"
        r"|\blook\s+at\s+my\s+screen\b",
        low,
    ))


def _promotion_approval(text: str):
    """Map a short explicit consent in chat to a pending gate action.

    Returns (action, candidate_id) or None. Only fires while a
    permission is actually pending, so casual conversation is untouched.
    """
    try:
        from tools import promotion_gate as _pg
        pending = _pg.pending_permissions()
    except Exception:
        return None
    if not pending:
        return None
    low = (text or "").strip().lower()
    if len(low.split()) > 6:
        return None
    short_yes = low in ("tak", "ok", "dobrze", "jasne") or any(
        w in low for w in ("testuj", "awansuj", "promuj", "popraw", "napraw", "zezwalam", "pozwalam", "zgoda"))
    if not short_yes:
        return None
    for p in pending:
        cid, status = p["id"], p["status"]
        if status == "awaiting_test_permission" and "awansuj" not in low and "popraw" not in low and "napraw" not in low:
            return ("test", cid)
        if status == "awaiting_promotion_permission" and (
                "awansuj" in low or "promuj" in low or low in ("tak", "ok", "dobrze", "jasne")):
            return ("promote", cid)
        if status == "awaiting_fix_permission" and (
                "popraw" in low or "napraw" in low or low in ("tak", "ok", "dobrze", "jasne")):
            return ("fix", cid)
    return None


def _pending_choices() -> list:
    """Clickable quick-reply choices for the GUI, from live pending state.

    Gate consents take precedence (exact consent phrases as text);
    otherwise a saved pending offer offers Tak/Nie.
    """
    choices = []
    try:
        from tools import promotion_gate as _pg
        for p in _pg.pending_permissions():
            cid, st = p["id"], p["status"]
            _map = {
                "awaiting_test_permission": ("Tak, testuj", f"tak, testuj {cid}"),
                "awaiting_promotion_permission": ("Tak, awansuj", f"tak, awansuj {cid}"),
                "awaiting_fix_permission": ("Tak, popraw", f"tak, popraw {cid}"),
            }
            if st in _map:
                _label, _text = _map[st]
                choices.append({"label": _label, "text": _text})
                choices.append({"label": "Nie", "text": "nie"})
                break
    except Exception:
        pass
    if not choices and _load_pending_offer():
        choices = [{"label": "Tak, zrób to", "text": "tak, zrób"},
                   {"label": "Nie", "text": "nie"}]
    return choices


def _handle_promotion(arg: str = "") -> dict:
    """Promotion-gate chat commands. Nothing is tested or promoted
    without the owner's explicit permission in this conversation."""
    from tools import promotion_gate as _pg

    def _ret(reply):
        return {"ok": True, "cmd": "chat", "reply": reply, "choices": _pending_choices(),
                "model": "promotion-gate", "rule_only": True, "latency_ms": 0.0}

    raw = (arg or "").strip()
    low = raw.lower()
    if low in ("", "list", "status", "lista"):
        return _ret(_pg.render_list())
    parts = raw.split(None, 1)
    cmd = parts[0].lower() if parts else ""
    rest = parts[1] if len(parts) > 1 else ""
    cand = _pg.find_candidate(rest) if rest else None
    cid = cand["id"] if cand else rest.strip()
    if cmd in ("ask-test", "ask"):
        r = _pg.ask_test(cid)
        if not r.get("ok"):
            return _ret(f"Bramka awansu: {r.get('error')}")
        return _ret(f"Znalazłam kandydata: {r['candidate']['name']} ({cid}).\n"
                    f"Czy pozwolisz mi go przetestować w izolacji (bez ruszania głównego kodu)?\n"
                    f"Jeśli tak, napisz: tak, testuj {cid}")
    if cmd == "test":
        r = _pg.approve_and_test(cid)
        if not r.get("ok"):
            return _ret(f"Bramka awansu: {r.get('error')}")
        reply = _pg.render_eval(cid, r)
        if r.get("passed"):
            _pg.ask_promote(cid)
            reply += f"\nCzy pozwolisz mi awansować {cid} do głównego kodu? Jeśli tak, napisz: tak, awansuj {cid}"
        else:
            _pg.ask_fix(cid)
            reply += f"\nCzy pozwolisz mi poprawić {cid} i ponowić test? Jeśli tak, napisz: tak, popraw {cid}"
        return _ret(reply)
    if cmd == "ask-promote":
        r = _pg.ask_promote(cid)
        if not r.get("ok"):
            return _ret(f"Bramka awansu: {r.get('error')}")
        return _ret(f"Test kandydata {cid} jest OK. Czy pozwolisz mi awansować go do głównego kodu?\n"
                    f"Jeśli tak, napisz: tak, awansuj {cid}")
    if cmd == "promote":
        r = _pg.approve_promote(cid)
        if not r.get("ok"):
            return _ret(f"Bramka awansu: {r.get('error')}")
        return _ret(f"Awans wykonany ({cid}): {'; '.join(r.get('copied') or [])}.\n"
                    "Pliki są gotowe do commita (bramka nie commituje sama) — mogę przygotować commit na Twoją prośbę.")
    if cmd == "ask-fix":
        r = _pg.ask_fix(cid)
        if not r.get("ok"):
            return _ret(f"Bramka awansu: {r.get('error')}")
        return _ret(f"Znalazłam błędy w {cid} (szczegóły w ostatnim raporcie testu). "
                    f"Czy pozwolisz mi je poprawić i ponowić test?\nJeśli tak, napisz: tak, popraw {cid}")
    if cmd == "fix":
        def _fix(_cid):
            c2 = _pg.find_candidate(_cid)
            res = _handle_goose_do(
                f"Napraw kandydata bramki awansu '{_cid}' ({c2['name'] if c2 else ''}). "
                f"Pliki i testy: {', '.join(c2['tests'] if c2 else [])}. "
                "WAŻNE: używaj PRAWDZIWEJ implementacji z tools/memory_indexer.py "
                "(MemoryIndexer(slots_manager), async index_document(...), worker()) — "
                "NIE twórz lokalnych klas-mocków o nazwie MemoryIndexer i nie zostawiaj atrap udających implementację. "
                "Popraw przede wszystkim PLIK TESTOWY (importy z tools.memory_indexer, prawdziwe wywołania API, "
                "atrapa tylko dla managera slotów) oraz benchmark tak, aby używał prawdziwej klasy. "
                f"Uruchom tylko te testy poleceniem: .venv/bin/python -m pytest {' '.join(c2['tests'] if c2 else [])} -q. "
                "Nie uruchamiaj pełnego zestawu pytest. Napraw błędy tak, aby te testy przeszły; "
                "nie zmieniaj plików spoza listy kandydata.")
            return (res.get("reply") or "")[:500]
        r = _pg.approve_and_fix(cid, fix_fn=_fix)
        if not r.get("ok"):
            return _ret(f"Bramka awansu: {r.get('error')}")
        reply = _pg.render_eval(cid, r)
        if r.get("fix_note"):
            reply += f"\nPoprawka agenta: {r['fix_note']}"
        if r.get("passed"):
            _pg.ask_promote(cid)
            reply += f"\nCzy pozwolisz mi awansować {cid} do głównego kodu? Jeśli tak, napisz: tak, awansuj {cid}"
        else:
            _pg.ask_fix(cid)
            reply += f"\nCzy pozwolisz mi poprawić {cid} i ponowić test? Jeśli tak, napisz: tak, popraw {cid}"
        return _ret(reply)
    return _ret("Nie rozumiem polecenia bramki. Dostępne: /promote (lista), "
                "/promote ask-test <id>, /promote test <id> (po zgodzie), "
                "/promote ask-promote <id>, /promote promote <id> (po zgodzie), "
                "/promote ask-fix <id>, /promote fix <id> (po zgodzie).\n" + _pg.render_list())


def _handle_self_check(task_text: str = "") -> dict:
    """Grounded self-diagnosis from live probes only (no LLM guessing):
    switches, autonomy breaker, Ollama, runner choice, git, test
    cache, Vault and chat-history size. Never raises."""
    _t0 = time.monotonic()
    lines = ["Self-check (dane na żywo, bez zgadywania):"]
    try:
        sw = _read_switches()
        on = sorted(k for k, v in sw.items() if v is True)
        off = sorted(k for k, v in sw.items() if v is False)
        lines.append(f"- Przełączniki ON: {', '.join(on) or 'brak'}")
        lines.append(f"- Przełączniki OFF: {', '.join(off) or 'brak'}")
        lines.append(f"- Model czatu: {sw.get('ollama_model') or '?'}")
    except Exception:
        lines.append("- Przełączniki: ?")
    try:
        from tools import autonomous_loop as _al
        _h = _al.autonomy_health()
        _paused, _rem = _al.autonomy_pause_remaining()
        _auto = "włączona" if _read_switches().get("autonomous_loop", False) else "wyłączona"
        _pause_txt = f"{_rem}s" if _paused else "brak"
        lines.append(f"- Autonomia: {_auto}; porażki z rzędu: {int(_h.get('consecutive_failures') or 0)}; pauza hamulca: {_pause_txt}")
        _etot, _eok10 = _autonomy_episode_counts()
        lines.append(f"- Epizody autonomii: {_etot} łącznie, z ostatnich 10 udanych {_eok10}")
    except Exception:
        lines.append("- Autonomia: ?")
    try:
        _ping = ollama.ping(timeout=2)
        _lm = ollama.list_models(timeout=3)
        _names = ", ".join(_lm.get("models") or []) or "brak"
        lines.append(f"- Ollama: {'działa' if _ping.get('ok') else 'NIE odpowiada'}; modele: {_names}")
    except Exception:
        lines.append("- Ollama: ?")
    try:
        from tools import runner as _r
        _srv = _r.find_server()
        lines.append(f"- Runner lokalny: {Path(_srv['path']).name if _srv else 'brak'}")
    except Exception:
        lines.append("- Runner lokalny: ?")
    try:
        _gs = subprocess.run(["git", "-C", str(BASE), "status", "--porcelain"], capture_output=True, text=True, timeout=5)
        _dirty = sum(1 for ln in (_gs.stdout or "").splitlines() if ln and not ln.startswith("??"))
        _untracked = sum(1 for ln in (_gs.stdout or "").splitlines() if ln.startswith("??"))
        _br = subprocess.run(["git", "-C", str(BASE), "branch", "--show-current"], capture_output=True, text=True, timeout=5)
        _ahead = subprocess.run(["git", "-C", str(BASE), "rev-list", "--count", f"origin/{_br.stdout.strip()}..HEAD"], capture_output=True, text=True, timeout=5)
        lines.append(f"- Git: gałąź {_br.stdout.strip() or '?'} (+{_ahead.stdout.strip() or '?'} do push); zmienione trackowane: {_dirty}, nietrackowane: {_untracked}")
    except Exception:
        lines.append("- Git: ?")
    try:
        _cache = json.loads((BASE / ".pytest_cache" / "v" / "cache" / "lastfailed").read_text(encoding="utf-8"))
        _main_red = sum(1 for k in _cache if k.startswith("tests/"))
        _lab_red = sum(1 for k in _cache if "wren-lab" in k)
        lines.append(f"- Testy (ostatni zapisany run, nie bieżący): główne {_main_red} czerwonych, wren-lab {_lab_red}")
    except Exception:
        lines.append("- Testy (cache): brak danych")
    try:
        from tools import lessons_memory as _lm
        _lc = _lm.counts()
        lines.append(f"- Lekcje: {sum(_lc.values())} wpisów (poprawek użytkownika: {_lc.get('user_correction', 0)}); notatka Vault: Wren-Knowledge/lessons.md")
    except Exception:
        lines.append("- Lekcje: ?")
    try:
        from tools import promotion_gate as _pg
        _pend = _pg.pending_permissions()
        _cands = [c["id"] for c in _pg.discover() if c["status"] not in ("promoted", "missing")]
        lines.append(f"- Bramka awansu: kandydaci: {', '.join(_cands) or 'brak'}; czeka na decyzję: {', '.join(p['id'] for p in _pend) or 'nic'}")
    except Exception:
        lines.append("- Bramka awansu: ?")
    try:
        _vd = _vault_dir()
        _notes = _list_vault_notes(limit=500)
        lines.append(f"- Vault (Obsidian): {_vd} ({len(_notes)} notatek)")
    except Exception:
        lines.append("- Vault: ?")
    try:
        lines.append(f"- Historia czatu: {len(_read_chat_history(1000))} wpisów")
    except Exception:
        pass
    lines.append("- Uwaga: to są fakty z sond; ocena braków strategicznych to osobna rozmowa.")
    return {"ok": True, "cmd": "chat", "reply": "\n".join(lines), "model": "self-check",
            "rule_only": True, "latency_ms": round((time.monotonic() - _t0) * 1000, 1)}


def _handle_chat(text: str) -> dict:
    global _LAST_CHAT_ACTIVITY_TS
    stripped = (text or "").strip()
    _LAST_CHAT_ACTIVITY_TS = time.time()
    sw_now = _read_switches()
    _low = stripped.lower()
    if _low.startswith(("/selfcheck", "/self-check")) or any(
            p in _low for p in ("self-check", "self check", "autodiagnoza",
                                "sprawdź siebie", "co u ciebie nie działa",
                                "czego ci brakuje")):
        res = _handle_self_check(stripped)
        _analysis = _call_llm_raw(
            f"User asked: {text}\n\nSelf-check facts (live probes):\n{res.get('reply') or ''}\n\n"
            "Answer in Polish in your own words: interpret this state — what works, what is weak or missing "
            "(also vs mini-AGI if asked), grounded ONLY in these facts. Be concrete (3-5 short bullets). "
            "Do not invent numbers or features not present above."
        )
        if _analysis:
            res = {**res, "reply": _analysis}
        res = {**res, "choices": _pending_choices()}
        _append_chat_history(stripped, res.get("reply") or "",
                             "self-check + model czatu" if _analysis else res.get("model"))
        return res
    _corr = None
    for _pfx in ("/correct", "/poprawka", "poprawka:", "zapamiętaj, że", "zapamiętaj że", "zapamietaj, ze"):
        if _low.startswith(_pfx):
            _corr = stripped[len(_pfx):].strip(" :")
            break
    if _corr:
        try:
            from tools import lessons_memory as _lm
            _lm.record_user_correction(_corr)
        except Exception:
            pass
        res = {"ok": True, "cmd": "chat", "reply": f"Zapamiętałam poprawkę: {_corr}",
               "model": "lessons", "rule_only": True, "latency_ms": 0.0}
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    _ckpt = _autonomy_checkpoint_decision(stripped)
    if _ckpt == "continue":
        _write_autonomy_checkpoint({"status": "continue", "ts": time.time()})
        res = {"ok": True, "cmd": "chat", "reply": "Kontynuuję autonomię.",
               "model": "autonomy-gate", "rule_only": True, "latency_ms": 0.0}
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if _ckpt == "stop":
        _write_autonomy_checkpoint({"status": "stop", "ts": time.time()})
        _clear_pending_offer()
        _handle_set_switch("autonomous_loop", False)
        res = {"ok": True, "cmd": "chat",
               "reply": "Zatrzymuję autonomię — nie kontynuuję po porażkach. Możesz ją włączyć ponownie przełącznikiem w GUI.",
               "model": "autonomy-gate", "rule_only": True, "latency_ms": 0.0}
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if _low in ("nie", "nie teraz", "anuluj", "nie, dziękuję", "nie dziekuje"):
        _pends = []
        try:
            from tools import promotion_gate as _pg
            _pends = _pg.pending_permissions()
        except Exception:
            _pends = []
        if _pends:
            _cid = _pends[0]["id"]
            _cancel = _pg.cancel_pending(_cid)
            res = {"ok": True, "cmd": "chat",
                   "reply": f"Rozumiem — nie kontynuuję. '{_cid}' cofam do stanu: {_cancel.get('status')}. Możesz wrócić do tego tematu w każdej chwili.",
                   "model": "promotion-gate", "rule_only": True, "latency_ms": 0.0}
            _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
            return res
        if _load_pending_offer():
            _clear_pending_offer()
            res = {"ok": True, "cmd": "chat", "reply": "Dobrze, odpuszczam tamtą propozycję.",
                   "model": "pending-gate", "rule_only": True, "latency_ms": 0.0}
            _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
            return res
    _promo = _promotion_approval(stripped)
    if _promo:
        _act, _cid = _promo
        res = _handle_promotion(f"{_act} {_cid}")
        if _act in ("test", "fix"):
            _analysis = _call_llm_raw(
                f"User asked: {text}\n\nPromotion gate result:\n{res.get('reply') or ''}\n\n"
                "Answer in Polish in your own words: interpret this verdict — what works, what is broken and what needs fixing, grounded ONLY in these facts. Be concrete. Do not invent results not present above."
            )
            if _analysis:
                res = {**res, "reply": _analysis}
                try:
                    from tools import promotion_gate as _pg2
                    _st = ((_pg2.load_state().get("candidates") or {}).get(_cid) or {}).get("status")
                    _hint = {
                        "awaiting_promotion_permission": f"tak, awansuj {_cid}",
                        "awaiting_fix_permission": f"tak, popraw {_cid}",
                        "awaiting_test_permission": f"tak, testuj {_cid}",
                    }.get(_st or "")
                    if _hint:
                        res = {**res, "reply": (res.get("reply") or "") +
                               f"\n\nAby kontynuować, napisz: {_hint}"}
                except Exception:
                    pass
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if _low.startswith("/promote"):
        res = _handle_promotion(stripped[len("/promote"):].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    _promo_q = _low.split("przetestuj", 1)[1].strip() if "przetestuj" in _low else ""
    if _promo_q or any(p in _low for p in ("awansu", "promoc", "nowe narzędzie", "nowy tool", "czeka na awans")):
        res = _handle_promotion(f"ask-test {_promo_q}" if _promo_q else "list")
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if sw_now.get("duplex_listening", False):
        _stop_speaking()
    if stripped.lower().startswith("/cam ") or stripped.lower() == "/cam":
        res = _handle_camera_ask(stripped[4:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/camera ") or stripped.lower() == "/camera":
        res = _handle_camera_ask(stripped[7:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/see ") or stripped.lower() == "/see":
        res = _handle_camera_ask(stripped[4:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if sw_now.get("camera", False) and _is_camera_intent(stripped):
        res = _handle_camera_ask(stripped)
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if sw_now.get("screen", False) and _is_screen_intent(stripped):
        res = _handle_screen_ask(stripped)
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/gh ") or stripped.lower() == "/gh":
        res = _handle_gh(stripped[3:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/drive ") or stripped.lower() == "/drive":
        res = _handle_drive(stripped[6:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/remind ") or stripped.lower() == "/remind":
        res = _handle_remind(stripped[7:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/screen ") or stripped.lower() == "/screen":
        res = _handle_screen_ask(stripped[7:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/mail ") or stripped.lower() == "/mail":
        res = _handle_mail(stripped[5:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/worker ") or stripped.lower() == "/worker":
        res = _handle_worker(stripped[7:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/learn ") or stripped.lower() == "/learn":
        res = _handle_learn(stripped[6:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/web ") or stripped.lower() == "/web":
        res = _handle_web_read(stripped[4:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/gui ") or stripped.lower() == "/gui":
        res = _handle_gui_control(stripped[4:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    if stripped.lower().startswith("/note "):
        body = stripped[6:].strip()
        if "|" in body:
            title, content = [x.strip() for x in body.split("|", 1)]
        else:
            title, content = f"Wren Note {time.strftime('%Y-%m-%d %H-%M')}", body
        p = _safe_vault_path(title)
        if p is not None:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content + "\n", encoding="utf-8")
            return {"ok": True, "cmd": "chat", "reply": f"Saved note to Vault: `{p.name}`", "model": "vault", "rule_only": True, "latency_ms": 0.0}
    if stripped.lower().startswith("/do "):
        res = _handle_goose_do(stripped[4:].strip())
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    _pending_now = _load_pending_offer()
    if _pending_now and _is_gibberish_short(stripped):
        res = {"ok": True, "cmd": "chat",
               "reply": (f"Nie usłyszałam pewnie tego, co powiedziałeś (\"{stripped}\").\n"
                         f"Chodziło Ci o moją ostatnią propozycję: {_pending_now.get('question', '')[-300:]}\n"
                         "Powtórz proszę krótko — na przykład „tak, zrób”."),
               "model": "pending-gate", "rule_only": True, "latency_ms": 0.0,
               "choices": [{"label": "Tak, zrób to", "text": "tak, zrób"},
                           {"label": "Nie", "text": "nie"}]}
        _append_chat_history(stripped, res.get("reply") or "", res.get("model"))
        return res
    _local_res = _handle_local_readonly_query(stripped)
    if _local_res is not None:
        _append_chat_history(stripped, _local_res.get("reply") or "", _local_res.get("model"))
        return _local_res
    from gui import chat as gui_chat
    from tools import runner as _runner
    t0 = time.monotonic()
    ctx = _heartbeat_context_line().strip()
    rag = _vault_rag_context(text).strip()
    wmem = _working_memory_context().strip()
    orig_sys = _runner.SYSTEM_PROMPT
    already_spoke = False
    try:
        _lessons_ctx = ""
        try:
            from tools import lessons_memory as _lm
            _lessons_ctx = _lm.summarize_for_planner(max_chars=600, kinds=("user_correction", "best_practice"))
        except Exception:
            pass
        _self_facts_ctx = ""
        try:
            _self_facts_ctx = _self_knowledge_facts_line()
        except Exception:
            pass
        _pending_ctx = ""
        _pending = _load_pending_offer()
        if _pending and _is_short_affirmation(stripped):
            _pending_ctx = (
                "[Pending offer from your earlier reply — the user is answering it NOW, possibly after a long pause. "
                f"Their reply: {stripped!r}. Your earlier message ended with / contained this offer or question:\n"
                f"{_pending.get('question', '')[-600:]}\n"
                "Treat their short reply as the answer to that offer (yes = do it / proceed as offered; "
                "unclear = ask one clarifying question that references the offer). "
                "Do not pretend you do not know what they mean.]"
            )
            _clear_pending_offer()
        extra = "\n".join(x for x in (ctx, rag, wmem, _lessons_ctx, _self_facts_ctx, _pending_ctx) if x)
        if extra:
            _runner.SYSTEM_PROMPT = orig_sys + "\n" + extra
        res = gui_chat.chat_turn(text)
        reply = res.get("reply") or ""
        if "the brain could not answer that" in reply.lower():
            # Automatic fallback to compact local Ollama when cloud hits 429 or context overflows
            try:
                ping = ollama.ping(timeout=2)
                if ping.get("ok"):
                    fb_model = _pick_vision_ollama_model()
                    fb_sys = (
                        "You are Wren, a warm, concise local AI companion running on Linux. "
                        "Always reply in the exact language the user spoke (Polish if Polish, English if English)."
                    )
                    fb = ollama.generate(model=fb_model, user_text=stripped, system_prompt=fb_sys, timeout_s=45)
                    if fb.get("ok") and (fb.get("text") or fb.get("reply") or "").strip():
                        reply = (fb.get("text") or fb.get("reply") or "").strip()
                        res = {"ok": True, "reply": reply, "model": f"{fb_model} (fallback)", "rule_only": False}
            except Exception:
                pass
        import re as _re
        m_plan = _re.search(r"\[\[PLAN:\s*(.+?)\]\]", reply, _re.S)
        if m_plan and _read_switches().get("working_memory", True):
            try:
                from tools import autonomous_loop as auto_loop
                cand_plan = m_plan.group(1).strip()
                cur_plan = auto_loop.read_plan()
                cur_has_boxes = bool(_re.search(r"^\s*-\s*\[[ xX]\]", cur_plan, _re.M))
                cand_boxes = _re.findall(r"^\s*-\s*\[[ xX]\]", cand_plan, _re.M)
                # Protect active checkbox plans from casual 1-line chat overwrites
                if not (cur_has_boxes and len(cand_boxes) < 2):
                    auto_loop.write_plan(cand_plan)
            except Exception:
                pass
            reply = _re.sub(r"\[\[PLAN:\s*.+?\]\]", "", reply, flags=_re.S).strip()
        _tag_tools = (
            ("CAM", _re.compile(r"\[\[CAM:\s*(.+?)\]\]", _re.S), "camera", _handle_camera_ask),
            ("SCREEN", _re.compile(r"\[\[SCREEN:\s*(.+?)\]\]", _re.S), "screen", _handle_screen_ask),
            ("GH", _re.compile(r"\[\[GH:\s*(.+?)\]\]", _re.S), "github_access", _handle_gh),
            ("DRIVE", _re.compile(r"\[\[DRIVE:\s*(.+?)\]\]", _re.S), "gdrive_access", _handle_drive),
            ("MAIL", _re.compile(r"\[\[MAIL:\s*(.+?)\]\]", _re.S), None, _handle_mail),
            ("WORKER", _re.compile(r"\[\[WORKER:\s*(.+?)\]\]", _re.S), "subagent_worker", _handle_worker),
            ("DO", _re.compile(r"\[\[DO:\s*(.+?)\]\]", _re.S), "goose_hands", _handle_goose_do),
            ("LEARN", _re.compile(r"\[\[LEARN:\s*(.+?)\]\]", _re.S), "browser_web", _handle_learn),
            ("WEB", _re.compile(r"\[\[WEB:\s*(.+?)\]\]", _re.S), "browser_web", _handle_web_read),
            ("GUI", _re.compile(r"\[\[GUI:\s*(.+?)\]\]", _re.S), "app_control", _handle_gui_control),
            ("SELFCHECK", _re.compile(r"\[\[SELFCHECK:\s*(.*?)\]\]", _re.S), None, _handle_self_check),
            ("PROMOTE", _re.compile(r"\[\[PROMOTE:\s*(.+?)\]\]", _re.S), None, _handle_promotion),
        )
        _max_agent_steps = max(1, int(os.environ.get("WREN_AGENT_MAX_STEPS", "4")))
        _last_tool_out = ""
        for _step in range(_max_agent_steps):
            _found = None
            _sw_now = _read_switches()
            for _tname, _pat, _switch, _handler in _tag_tools:
                _m = _pat.search(reply)
                if not _m:
                    continue
                if _tname == "MAIL":
                    _enabled = bool(_sw_now.get("email_read_jaro", False) or _sw_now.get("email_read_wren", False))
                elif _switch is None:
                    _enabled = True
                else:
                    _enabled = bool(_sw_now.get(_switch, False))
                if _enabled:
                    _found = (_tname, _m.group(1).strip(), _handler)
                    break
            if _found is None:
                break
            _tname, _targ, _handler = _found
            if _tname == "MAIL" and _targ.lower().startswith("send"):
                break
            _tool_res = _handler(_targ)
            _last_tool_out = (_tool_res.get("reply") or "")[:2200]
            if _tname == "CAM":
                reply = _last_tool_out or reply
                already_spoke = bool(_read_switches().get("voice", False) or _read_switches().get("look_and_talk", False))
                break
            if _tname == "SCREEN":
                reply = _last_tool_out or reply
                already_spoke = bool(_read_switches().get("voice", False))
                break
            if _tname in ("LEARN", "GUI"):
                reply = _last_tool_out or reply
                break
            if _tname == "SELFCHECK":
                _prompt = (
                    f"User asked: {text}\n\nSelf-check facts (live probes):\n{_last_tool_out}\n\n"
                    "Answer in Polish in your own words: interpret this state — what works, what is weak or missing "
                    "(also vs mini-AGI if asked), grounded ONLY in these facts. Be concrete (3-5 short bullets). "
                    "Do not invent numbers or features not present above."
                )
            else:
                _prompt = (
                    f"User asked: {text}\n\nTool {_tname} result:\n{_last_tool_out}\n\n"
                    "You are an agent in the middle of the user's task. Look at the tool result: "
                    "if the task is NOT yet complete and one more tool step is genuinely needed, reply ONLY with ONE tag, "
                    "e.g. [[DO: <task>]], [[WEB: <query>]], [[SCREEN: <question>]], [[CAM: <question>]], [[WORKER: <subtask>]]. "
                    "Otherwise give the final answer now, concisely, in the user's language (Polish if Polish). Do not mention tags."
                )
            _next = _call_llm_raw(_prompt)
            reply = _next or _last_tool_out or reply
        if _last_tool_out and not _re.sub(r"\[\[(?:DO|WEB|GUI|LEARN|WORKER|GH|DRIVE|MAIL|PLAN|CAM|SCREEN|SELFCHECK|PROMOTE):.*?\]\]", "", reply, flags=_re.S).strip():
            reply = _last_tool_out
        reply = _re.sub(r"\[\[(?:DO|WEB|GUI|LEARN|WORKER|GH|DRIVE|MAIL|PLAN|CAM|SCREEN|SELFCHECK|PROMOTE):.*?\]\]", "", reply, flags=_re.S).strip()
    finally:
        _runner.SYSTEM_PROMPT = orig_sys
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    if _reply_is_offer(reply):
        _save_pending_offer(reply, stripped)
    else:
        _clear_pending_offer()
    _append_chat_history(stripped, reply, res.get("model"))
    if reply and not already_spoke and _read_switches().get("voice", False):
        _speak_async(reply)
    return {
        "ok": bool(res.get("ok")),
        "cmd": "chat",
        "reply": reply,
        "choices": _pending_choices(),
        "model": res.get("model") or "",
        "rule_only": bool(res.get("rule_only")),
        "latency_ms": dt_ms,
    }


_STDOUT_LOCK = threading.Lock()
_VOSK_MODELS: dict[str, object] = {}
_MIC_LOCK = threading.Lock()
_MIC_BUSY = False
_CHAT_BUSY = False


def _emit(payload: dict) -> None:
    with _STDOUT_LOCK:
        print(json.dumps(payload, ensure_ascii=False), flush=True)


def _stt_model_dir() -> Path | None:
    vid = str(_read_switches().get("tts_voice") or DEFAULT_VOICE).lower()
    pl_dir = BASE / "models" / "vosk-model-small-pl-0.22"
    en_dir = BASE / "models" / "vosk-model-small-en-us-0.15"
    if vid.startswith("en") and en_dir.exists():
        return en_dir
    if pl_dir.exists():
        return pl_dir
    if en_dir.exists():
        return en_dir
    return None


def _get_vosk_model():
    mdir = _stt_model_dir()
    if mdir is None:
        return None
    key = str(mdir)
    if key not in _VOSK_MODELS:
        import vosk
        vosk.SetLogLevel(-1)
        _VOSK_MODELS[key] = vosk.Model(key)
    return _VOSK_MODELS[key]


def _is_speaking() -> bool:
    cooldown = 0.6 if _read_switches().get("duplex_listening", False) else 1.5
    with _SPEAK_LOCK:
        if _SPEAK_ACTIVE:
            return True
        if any(p.poll() is None for p in _SPEAK_PROCS):
            return True
        if _SPEAK_ENDED_AT and (time.monotonic() - _SPEAK_ENDED_AT) < cooldown:
            return True
        return False


def _record_and_transcribe_once(max_sec: float = 10.0, silence_sec: float = 1.4) -> str:
    import vosk
    model = _get_vosk_model()
    if model is None:
        raise RuntimeError("No Vosk STT model found in models/")
    rec = vosk.KaldiRecognizer(model, 16000)
    proc = subprocess.Popen(
        ["pw-record", "--raw", "--format=s16", "--rate=16000", "--channels=1", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    t0 = time.monotonic()
    last_voice = t0
    heard_any = False
    chunks: list[str] = []
    try:
        while time.monotonic() - t0 < max_sec:
            if _is_speaking():
                break
            data = proc.stdout.read(4000) if proc.stdout else b""
            if not data:
                break
            if rec.AcceptWaveform(data):
                res = json.loads(rec.Result() or "{}")
                txt = (res.get("text") or "").strip()
                if txt:
                    chunks.append(txt)
                    heard_any = True
                    last_voice = time.monotonic()
            else:
                part = json.loads(rec.PartialResult() or "{}")
                if (part.get("partial") or "").strip():
                    heard_any = True
                    last_voice = time.monotonic()
            if heard_any and (time.monotonic() - last_voice) >= silence_sec:
                break
        final = json.loads(rec.FinalResult() or "{}")
        ftxt = (final.get("text") or "").strip()
        if ftxt:
            chunks.append(ftxt)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=1)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    return " ".join(chunks).strip()


def _mic_listen_thread(auto_send: bool = True) -> None:
    global _MIC_BUSY
    if _read_switches().get("duplex_listening", False):
        _stop_speaking()
    with _MIC_LOCK:
        if _MIC_BUSY:
            return
        _MIC_BUSY = True
    _emit({"ok": True, "cmd": "stt_state", "listening": True})
    try:
        text = _record_and_transcribe_once(max_sec=12.0, silence_sec=1.4)
        if text:
            _emit({"ok": True, "cmd": "stt_result", "text": text, "auto_send": auto_send})
    except Exception as exc:
        _emit({"ok": False, "cmd": "stt_result", "error": str(exc), "text": "", "auto_send": False})
    finally:
        with _MIC_LOCK:
            _MIC_BUSY = False
        _emit({"ok": True, "cmd": "stt_state", "listening": False})


def _handsfree_worker() -> None:
    while True:
        time.sleep(0.4)
        try:
            sw = _read_switches()
            if not sw.get("handsfree", False):
                continue
            if _CHAT_BUSY or _is_speaking() or _MIC_BUSY:
                continue
            with _MIC_LOCK:
                if _MIC_BUSY:
                    continue
                _MIC_BUSY = True
            _emit({"ok": True, "cmd": "stt_state", "listening": True})
            try:
                text = _record_and_transcribe_once(max_sec=8.0, silence_sec=1.3)
                if text and len(text) >= 2 and not _is_speaking() and _read_switches().get("handsfree", False):
                    _emit({"ok": True, "cmd": "stt_result", "text": text, "auto_send": True})
            finally:
                with _MIC_LOCK:
                    _MIC_BUSY = False
                _emit({"ok": True, "cmd": "stt_state", "listening": False})
        except Exception:
            time.sleep(1.5)


def _goose_uses_local_provider() -> bool:
    """Return True when the selected terminal agent uses a local provider."""
    if _terminal_agent_name() == "hermes":
        return os.environ.get("WREN_HERMES_LOCAL", "1").strip().lower() not in {"0", "false", "no", "off"}
    cfg = Path.home() / ".config" / "goose" / "config.yaml"
    try:
        if cfg.is_file():
            for ln in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = ln.strip()
                if s.startswith("GOOSE_PROVIDER:"):
                    prov = s.split(":", 1)[1].strip().strip("'\"").lower()
                    return prov in ("ollama", "local", "lmstudio", "llamacpp")
    except Exception:
        pass
    return False


def _autonomy_sleep_seconds() -> tuple[int, str]:
    """Use a brisk cooldown for 100% local runs and 180s for cloud APIs to respect rate limits."""
    sw = _read_switches()
    active_model = str(sw.get("ollama_model") or "").strip().lower()
    wren_is_cloud = active_model.startswith("api:")
    goose_is_local = _goose_uses_local_provider()
    if not wren_is_cloud and goose_is_local:
        return max(5, int(os.environ.get("WREN_AUTO_LOCAL_INTERVAL", "45"))), "local"
    return max(30, int(os.environ.get("WREN_AUTO_INTERVAL", "180"))), "cloud"


def _autonomous_worker() -> None:
    max_steps = max(1, int(os.environ.get("WREN_AUTO_MAX_STEPS", "40")))
    step = 0
    while True:
        time.sleep(2.0)
        try:
            from tools import autonomous_loop as auto_loop
            if not _read_switches().get("autonomous_loop", False):
                step = 0
                continue
            if not auto_loop.should_continue(step, max_steps):
                continue
            _paused, _remain_s = auto_loop.autonomy_pause_remaining()
            if _paused:
                continue
            if auto_loop.retry_wait_remaining() > 0:
                continue  # deferred rate-limited task still cooling down
            try:
                from tools import cloud_api as _cloud_api
                if _cloud_api.cooldown_remaining() > 0:
                    continue  # provider rate-limit cooldown: do not start a cycle into a 429
            except Exception:
                pass
            _consec_now = int(auto_loop.autonomy_health().get("consecutive_failures") or 0)
            if _consec_now >= 1 and _user_recently_present():
                if not _autonomy_ask_user(_consec_now):
                    continue
            if _CHAT_BUSY or _MIC_BUSY:
                continue
            step += 1
            _emit({"ok": True, "cmd": "term_start", "task": f"Autonomy step {step}/{max_steps}"})
            res = auto_loop.run_one_cycle(
                step,
                _vault_dir(),
                lambda _t: _handle_goose_do(_t, source="autonomy"),
                _handle_learn,
                _handle_worker,
                log_fn=lambda ln: _emit({"ok": True, "cmd": "term_line", "line": ln}),
            )
            badge = "✓" if res.get("ok") else "✗"
            wait_s, mode = _autonomy_sleep_seconds()
            _consec = int(auto_loop.autonomy_health().get("consecutive_failures") or 0)
            if _consec:
                wait_s = min(wait_s * (2 ** min(_consec, 3)), 3600)
            if res.get("rate_limited"):
                wait_s = min(max(wait_s, int(auto_loop.retry_wait_remaining() or 120) + 30), 900)
            _emit({"ok": True, "cmd": "term_line", "line": f"{badge} Step {step} ({res.get('action', '')[:90]}): {res.get('audit', '')[:160]} [next in {wait_s}s · {mode}]"})
            _emit({"ok": True, "cmd": "term_done", "rc": 0 if res.get("ok") else 1, "latency_ms": 0.0})
            for _ in range(wait_s):
                time.sleep(1.0)
                if not auto_loop.should_continue(step, max_steps):
                    break
        except Exception:
            time.sleep(10.0)


def main() -> int:
    global _CHAT_BUSY
    _init_saved_model()
    threading.Thread(target=_handsfree_worker, daemon=True).start()
    threading.Thread(target=_autonomous_worker, daemon=True).start()
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        cmd = ""
        try:
            req = json.loads(line)
            cmd = str(req.get("cmd", ""))
            if cmd == "heartbeat":
                resp = _handle_heartbeat()
            elif cmd == "set_model":
                resp = _handle_set_model(req.get("model", ""))
            elif cmd == "set_switch":
                resp = _handle_set_switch(req.get("key", ""), req.get("value", False))
            elif cmd == "set_voice":
                resp = _handle_set_voice(req.get("voice", ""))
            elif cmd == "add_api_key":
                resp = _handle_add_api_key(req.get("key", ""))
            elif cmd == "remove_api_key":
                resp = _handle_remove_api_key(req.get("provider", ""))
            elif cmd == "vault_read":
                resp = _handle_vault_read(req.get("path", ""))
            elif cmd == "vault_save":
                resp = _handle_vault_save(req.get("path", ""), req.get("content", ""))
            elif cmd == "test_voice":
                resp = _handle_test_voice(req.get("voice", ""))
            elif cmd == "mic_listen":
                threading.Thread(target=_mic_listen_thread, args=(True,), daemon=True).start()
                resp = {"ok": True, "cmd": "mic_listen"}
            elif cmd == "memory_add":
                resp = _handle_memory_add(req.get("text", ""))
            elif cmd == "memory_forget":
                resp = _handle_memory_forget(req.get("id", -1))
            elif cmd == "task_add":
                resp = _handle_task_add(req.get("text", ""))
            elif cmd == "task_toggle":
                resp = _handle_task_toggle(req.get("index", -1), bool(req.get("done", False)))
            elif cmd == "task_delete":
                resp = _handle_task_delete(req.get("index", -1))
            elif cmd == "get_history":
                resp = _handle_get_history()
            elif cmd == "clear_chat":
                resp = _handle_clear_chat()
            elif cmd == "chat":
                _CHAT_BUSY = True
                try:
                    resp = _handle_chat(req.get("text", ""))
                finally:
                    _CHAT_BUSY = False
            elif cmd == "quit":
                _stop_speaking()
                _emit({"ok": True, "cmd": "quit"})
                return 0
            else:
                resp = {"ok": False, "cmd": cmd, "error": f"Unknown cmd: {cmd}"}
        except Exception as exc:
            resp = {"ok": False, "cmd": cmd, "error": str(exc)}
        _emit(resp)
    _stop_speaking()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
