"""Advisory-only bridge from a planner REASON atom to lisp-reasoner."""

from __future__ import annotations

from tools.reasoner_client import ReasonerClient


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
        return {
            "status": "ERROR",
            "message": f"[reasoner] brak rekomendacji: {detail}",
        }
    body = response.get("body", "")
    if ":conclusion unknown" in body:
        return {
            "status": "UNKNOWN",
            "message": "[reasoner] brak rekomendacji: unknown",
        }
    return {
        "status": "OK",
        "message": f"[reasoner] rekomendacja informacyjna: {body}",
    }
