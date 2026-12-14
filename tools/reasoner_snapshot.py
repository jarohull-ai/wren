"""Build a small, allowlisted runtime snapshot for the symbolic Reasoner."""

from __future__ import annotations

import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT = BASE / "self" / "reasoner" / "knowledge.snapshot"
ALLOWLIST = ("self/active_plan.md",)
RUNTIME_SOURCE = "runtime-stat"
PLAN_READY_RULE = (
    '(rule :id "runtime-plan-ready-rule" '
    ':premises ((file-exists "self/active_plan.md") '
    '(file-readable "self/active_plan.md")) '
    ':conclusion (plan-ready "true"))'
)


def _fact_id(relation: str, path: str) -> str:
    safe_path = path.replace("/", "-").replace(".", "-")
    return f"runtime-{relation}-{safe_path}"


def _runtime_facts(base: Path, paths: tuple[str, ...]) -> list[str]:
    facts: list[str] = []
    for path in paths:
        target = base / path
        if target.is_file():
            facts.append(
                f'(fact :id "{_fact_id("file-exists", path)}" '
                f':subject "wren" :relation "file-exists" :object "{path}" '
                f':source "{RUNTIME_SOURCE}")'
            )
        if os.access(target, os.R_OK):
            facts.append(
                f'(fact :id "{_fact_id("file-readable", path)}" '
                f':subject "wren" :relation "file-readable" :object "{path}" '
                f':source "{RUNTIME_SOURCE}")'
            )
    return facts


def _is_replaced_runtime_fact(line: str, paths: tuple[str, ...]) -> bool:
    return (
        f':source "{RUNTIME_SOURCE}"' in line
        and (
            ':id "runtime-plan-ready"' in line
            or any(
                f':object "{path}"' in line
                and (
                    ':relation "file-exists"' in line
                    or ':relation "file-readable"' in line
                )
                for path in paths
            )
        )
    )


def refresh_snapshot(
    snapshot: Path = DEFAULT_SNAPSHOT,
    base: Path = BASE,
    paths: tuple[str, ...] = ALLOWLIST,
) -> list[str]:
    """Merge fresh allowlisted file facts and atomically replace snapshot."""
    existing = snapshot.read_text(encoding="utf-8") if snapshot.exists() else ""
    retained = [
        line
        for line in existing.splitlines()
        if line.strip() and not _is_replaced_runtime_fact(line, paths)
    ]
    if PLAN_READY_RULE not in retained:
        retained.append(PLAN_READY_RULE)
    facts = _runtime_facts(base, paths)
    content = "\n".join(retained + facts) + ("\n" if retained or facts else "")
    temporary = snapshot.with_name(snapshot.name + ".tmp")
    try:
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, snapshot)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return facts
