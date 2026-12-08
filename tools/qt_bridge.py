#!/usr/bin/env python3
"""Stdio JSON-lines bridge between Wren (Python) and the native Qt6/QML UI.

Zero HTTP servers, zero open ports — the Qt app spawns this script via QProcess
and exchanges one JSON object per line over stdin/stdout.
"""

import json
import os
import subprocess
import sys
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
VOICES_DIR = BASE / "voices"

# Curated LLM & TTS catalog for UMBRA/Hermes-style hardware-matched recommendations.
LLM_CATALOG = [
    {"id": "gemma4:e4b-it-qat", "label": "Gemma 4 E4B (QAT)", "ram_gb": 6.5, "lang": "PL / EN", "role": "Fast daily chat & Polish"},
    {"id": "gemma4:12b-it-qat", "label": "Gemma 4 12B (QAT)", "ram_gb": 10.0, "lang": "PL / EN", "role": "Best Polish quality & reasoning"},
    {"id": "gemma3:4b", "label": "Gemma 3 4B", "ram_gb": 4.0, "lang": "PL / EN", "role": "Lightweight fallback"},
    {"id": "llama3.2:3b", "label": "Llama 3.2 3B", "ram_gb": 2.5, "lang": "EN / basic PL", "role": "Ultra-fast minimal RAM"},
    {"id": "gemma3:1b", "label": "Gemma 3 1B", "ram_gb": 1.2, "lang": "EN / basic PL", "role": "Tiny edge model"},
]

TTS_CATALOG = [
    {"id": "pl_PL-gosia-medium", "label": "Piper PL · Gosia (medium)", "engine": "piper", "lang": "PL", "size_mb": 63, "role": "Natural Polish female voice (offline)"},
    {"id": "pl_PL-darkman-medium", "label": "Piper PL · Darkman (medium)", "engine": "piper", "lang": "PL", "size_mb": 63, "role": "Clear Polish male voice (offline)"},
    {"id": "pl_PL-mc_speech-medium", "label": "Piper PL · MC Speech", "engine": "piper", "lang": "PL", "size_mb": 63, "role": "Polish narrator voice (offline)"},
    {"id": "en_US-lessac-medium", "label": "Piper EN · Lessac (medium)", "engine": "piper", "lang": "EN", "size_mb": 63, "role": "Natural English voice (offline)"},
]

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


def _fit_badge(need_ram: float, total_ram: float) -> str:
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

    installed_voices = set()
    if VOICES_DIR.exists():
        for p in VOICES_DIR.glob("*.onnx"):
            installed_voices.add(p.stem)
    voices = []
    for v in TTS_CATALOG:
        voices.append({
            **v,
            "installed": v["id"] in installed_voices,
        })
    return llms, voices


def _handle_heartbeat() -> dict:
    t0 = time.monotonic()
    ping = ollama.ping(timeout=2)
    latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
    listed = ollama.list_models(timeout=2) if ping.get("ok") else {"ok": False, "models": []}
    models = listed.get("models", []) if listed.get("ok") else []
    route = brain.route("chat")
    active = route.get("model") or ""
    ram_total = _ram_gb()
    sw = _read_switches()
    memories = _read_live_memories(50)
    rec_llms, rec_voices = _build_recommendations(models, ram_total, active)
    return {
        "ok": True,
        "cmd": "heartbeat",
        "ts": time.time(),
        "ollama_ok": bool(ping.get("ok")),
        "ollama_latency_ms": latency_ms,
        "active_model": active,
        "backend": route.get("backend") or "llama",
        "models": models,
        "ram_total_gb": ram_total,
        "ram_used_pct": _ram_used_pct(),
        "gpu": _detect_gpu(),
        "cpu_cores": os.cpu_count() or 0,
        "memory_count": len(memories),
        "memories": memories,
        "switches": sw,
        "recommended_models": rec_llms,
        "recommended_voices": rec_voices,
    }


def _handle_set_model(model: str) -> dict:
    model = (model or "").strip()
    if model:
        os.environ["WREN_OLLAMA_MODEL"] = model
    else:
        os.environ.pop("WREN_OLLAMA_MODEL", None)
    return _handle_heartbeat()


def _handle_set_switch(key: str, value: bool) -> dict:
    sw = _read_switches()
    sw[str(key)] = bool(value)
    SWITCHES_PATH.parent.mkdir(parents=True, exist_ok=True)
    SWITCHES_PATH.write_text(json.dumps(sw, indent=2) + "\n", encoding="utf-8")
    return _handle_heartbeat()


def _handle_chat(text: str) -> dict:
    from gui import chat as gui_chat
    t0 = time.monotonic()
    res = gui_chat.chat_turn(text)
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    return {
        "ok": bool(res.get("ok")),
        "cmd": "chat",
        "reply": res.get("reply") or "",
        "model": res.get("model") or "",
        "rule_only": bool(res.get("rule_only")),
        "latency_ms": dt_ms,
    }


def main() -> int:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            cmd = req.get("cmd", "")
            if cmd == "heartbeat":
                resp = _handle_heartbeat()
            elif cmd == "set_model":
                resp = _handle_set_model(req.get("model", ""))
            elif cmd == "set_switch":
                resp = _handle_set_switch(req.get("key", ""), req.get("value", False))
            elif cmd == "chat":
                resp = _handle_chat(req.get("text", ""))
            elif cmd == "quit":
                print(json.dumps({"ok": True, "cmd": "quit"}), flush=True)
                return 0
            else:
                resp = {"ok": False, "error": f"Unknown cmd: {cmd}"}
        except Exception as exc:
            resp = {"ok": False, "error": str(exc)}
        print(json.dumps(resp, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
