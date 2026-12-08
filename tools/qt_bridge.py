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
    {"id": "pl-PL-ZofiaNeural", "label": "Edge Neural · Zofia (PL)", "engine": "edge-tts", "lang": "PL", "size_mb": 0, "role": "Naturalny polski głos kobiecy (neural)"},
    {"id": "pl-PL-MarekNeural", "label": "Edge Neural · Marek (PL)", "engine": "edge-tts", "lang": "PL", "size_mb": 0, "role": "Naturalny polski głos męski (neural)"},
    {"id": "pl_PL-darkman-medium", "label": "Piper Offline · Darkman (PL)", "engine": "piper", "lang": "PL", "size_mb": 63, "role": "100% offline polski głos męski"},
    {"id": "en-US-AriaNeural", "label": "Edge Neural · Aria (EN)", "engine": "edge-tts", "lang": "EN", "size_mb": 0, "role": "Natural English female voice"},
]

DEFAULT_VOICE = "pl-PL-ZofiaNeural"
_SPEAK_PROC = None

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
    return t[:800]


def _speak_async(text: str, voice_id: str | None = None) -> None:
    global _SPEAK_PROC
    clean = _clean_tts_text(text)
    if not clean:
        return
    if _SPEAK_PROC is not None and _SPEAK_PROC.poll() is None:
        try:
            _SPEAK_PROC.terminate()
        except Exception:
            pass
    vid = voice_id or _read_switches().get("tts_voice") or DEFAULT_VOICE
    edge_bin = os.path.expanduser("~/.local/bin/edge-tts")
    piper_bin = os.path.expanduser("~/.local/bin/piper")
    tmp_mp3 = "/tmp/wren-tts.mp3"
    if vid.endswith("Neural") and os.path.exists(edge_bin):
        cmd = [
            "bash", "-lc",
            f'"{edge_bin}" --voice "{vid}" --text "$1" --write-media "{tmp_mp3}" && mpv --no-video --really-quiet "{tmp_mp3}"',
            "_", clean,
        ]
        _SPEAK_PROC = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif os.path.exists(piper_bin):
        onnx = VOICES_DIR / f"{vid}.onnx"
        if onnx.exists():
            cmd = [
                "bash", "-lc",
                f'printf "%s" "$1" | "{piper_bin}" --model "{onnx}" --length_scale 0.92 --output-raw | pw-play --raw --rate 22050 --channels 1 --format s16 -',
                "_", clean,
            ]
            _SPEAK_PROC = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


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


def _handle_chat(text: str) -> dict:
    from gui import chat as gui_chat
    t0 = time.monotonic()
    res = gui_chat.chat_turn(text)
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    reply = res.get("reply") or ""
    if reply and _read_switches().get("voice", False):
        _speak_async(reply)
    return {
        "ok": bool(res.get("ok")),
        "cmd": "chat",
        "reply": reply,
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
            elif cmd == "set_voice":
                resp = _handle_set_voice(req.get("voice", ""))
            elif cmd == "test_voice":
                resp = _handle_test_voice(req.get("voice", ""))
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
