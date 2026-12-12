"""Security tools — GATED. Authorized work on own projects only.
- Allowed targets come ONLY from self/ALLOWED_TARGETS.txt.
- Default file contains localhost only. Editing the file does NOT
  make a target authorized — written permission does.
- Only safe, read-only checks: tool presence + localhost socket probe.
- No exploit code, no password cracking, no scanning of others.
"""
import shutil
import socket
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
KALI_TOP10 = ["nmap", "wireshark", "burpsuite", "msfconsole", "hydra",
               "john", "sqlmap", "aircrack-ng", "responder", "netexec",
               "zaproxy"]


def allowed_targets():
    p = BASE / "self" / "ALLOWED_TARGETS.txt"
    if not p.exists():
        return ["127.0.0.1", "localhost"]
    return [l.strip() for l in p.read_text().splitlines()
            if l.strip() and not l.strip().startswith("#")]


def check_tool_presence():
    return {t: bool(shutil.which(t)) for t in KALI_TOP10}


def safe_check(target):
    if target not in allowed_targets():
        return {"refused": True,
                "reason": (f"{target} is not in self/ALLOWED_TARGETS.txt "
                           "and no authorized target was given. "
                           "Security tools run only on systems you own "
                           "or have written permission to test.")}
    # Localhost-only, read-only: can we open a socket? No exploit.
    try:
        with socket.create_connection((target, 80), timeout=2):
            pass
        return {"target": target, "port_80": "open (socket connect only)"}
    except OSError as e:
        return {"target": target, "port_80": f"closed/unreachable ({e})",
                "note": "read-only probe only; nothing was exploited"}
