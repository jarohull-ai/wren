"""Advisory-only bridge from a planner REASON atom to lisp-reasoner."""

from __future__ import annotations

from tools.reasoner_client import ReasonerClient
from tools.reasoner_snapshot import ALLOWLIST


def _unknown_coverage(atom: str) -> str:
    """Classify an unknown file atom against the snapshot generator allowlist."""
    source = atom.strip()
    inner = source[1:-1].strip()
    parts = inner.split(None, 1)
    if len(parts) != 2 or parts[0] not in {"file-exists", "file-readable", "dir-exists"}:
        return "unscoped"
    argument = parts[1]
    if len(argument) >= 2 and argument[0] == '"' and argument[-1] == '"':
        path = argument[1:-1]
        return "covered" if path in ALLOWLIST else "out_of_coverage"
    return "unscoped"


def validate_atom(text: str) -> tuple[bool, str]:
    """Validate the small atom grammar before it crosses the process boundary."""
    if not isinstance(text, str) or not text.strip() or "\n" in text or "\r" in text:
        return False, "atom must be one line"
    source = text.strip()
    if not source.startswith("(") or not source.endswith(")"):
        return False, "atom must be a parenthesized list"
    inner = source[1:-1].strip()
    tokens = []
    index = 0
    while index < len(inner):
        while index < len(inner) and inner[index].isspace():
            index += 1
        if index >= len(inner):
            break
        if inner[index] == '"':
            start = index
            index += 1
            escaped = False
            closed = False
            while index < len(inner):
                char = inner[index]
                if escaped:
                    if char not in {'"', "\\", "n", "r", "t"}:
                        return False, "unsupported string escape"
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    index += 1
                    closed = True
                    break
                index += 1
            if not closed or escaped:
                return False, "unterminated string"
            tokens.append(inner[start:index])
            continue
        start = index
        while index < len(inner) and not inner[index].isspace():
            if inner[index] in "()\"":
                return False, "invalid atom token"
            index += 1
        if start == index:
            return False, "invalid atom token"
        tokens.append(inner[start:index])
    if len(tokens) < 2:
        return False, "atom needs a predicate and an argument"
    if any(token.startswith(":") for token in tokens):
        return False, "keywords are not atom arguments"
    return True, ""


def run_advisory(atom: str, client: ReasonerClient | None = None) -> dict:
    """Ask for a proof and return an informational, never-enforcing result."""
    valid, reason = validate_atom(atom)
    if not valid:
        return {
            "status": "ERROR",
            "message": f"[reasoner] brak rekomendacji: nieprawidłowy REASON ({reason})",
        }
    response = (client or ReasonerClient()).prove(atom)
    if response.get("status") != "OK":
        detail = response.get("error") or response.get("body") or "błąd techniczny"
        result = {
            "status": "ERROR",
            "message": f"[reasoner] brak rekomendacji: {detail}",
        }
        if response.get("msg_id"):
            result["msg_id"] = response["msg_id"]
        return result
    body = response.get("body", "")
    if ":conclusion unknown" in body:
        coverage = _unknown_coverage(atom)
        if coverage == "covered":
            message = "[reasoner] brak dowodu w pokryciu snapshotu"
        elif coverage == "out_of_coverage":
            message = "[reasoner] unknown: poza pokryciem snapshotu"
        else:
            message = "[reasoner] brak rekomendacji: unknown"
        result = {
            "status": "UNKNOWN",
            "coverage": coverage,
            "message": message,
        }
        if response.get("msg_id"):
            result["msg_id"] = response["msg_id"]
        return result
    result = {
        "status": "OK",
        "message": f"[reasoner] rekomendacja informacyjna: {body}",
    }
    if response.get("msg_id"):
        result["msg_id"] = response["msg_id"]
    return result
