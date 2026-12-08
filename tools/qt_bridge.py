#!/usr/bin/env python3
"""Stdio JSON-lines bridge between Wren (Python) and the native Qt6/QML UI.

Zero HTTP servers, zero open ports — the Qt app spawns this script via QProcess
and exchanges one JSON object per line over stdin/stdout.
"""

import json
import os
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


def _read_switches() -> dict:
    try:
        if SWITCHES_PATH.exists():
            return json.loads(SWITCHES_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"master": True, "tools": True}


def _memory_count() -> int:
    try:
        if MEMORIES_PATH.exists():
            data = json.loads(MEMORIES_PATH.read_text(encoding="utf-8"))
            rows = data.get("rows", []) if isinstance(data, dict) else []
            return sum(1 for r in rows if isinstance(r, dict) and r.get("status") == "live")
    except Exception:
        pass
    return 0


def _ram_gb() -> float:
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024 * 1024), 1)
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


def _handle_heartbeat() -> dict:
    t0 = time.monotonic()
    ping = ollama.ping(timeout=2)
    latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
    listed = ollama.list_models(timeout=2) if ping.get("ok") else {"ok": False, "models": []}
    models = listed.get("models", []) if listed.get("ok") else []
    route = brain.route("chat")
    sw = _read_switches()
    return {
        "ok": True,
        "cmd": "heartbeat",
        "ts": time.time(),
        "ollama_ok": bool(ping.get("ok")),
        "ollama_latency_ms": latency_ms,
        "active_model": route.get("model") or "",
        "backend": route.get("backend") or "llama",
        "models": models,
        "ram_total_gb": _ram_gb(),
        "ram_used_pct": _ram_used_pct(),
        "memory_count": _memory_count(),
        "switches": sw,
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
    return {"ok": True, "cmd": "set_switch", "key": key, "value": bool(value), "switches": sw}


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
