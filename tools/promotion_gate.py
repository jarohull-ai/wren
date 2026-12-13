"""Promotion gate for workbench experiments (human-in-the-loop).

An experiment (new tool/test living outside the tracked tree, or an
untracked WIP file) is never tested or promoted on the agent's say-so:
the flow is detect -> ask the owner's permission -> test in isolation
-> report verdict -> (fix loop with fresh permission) -> promote only
on a separate permission. State persists in self/promotion_state.json
so a restart cannot reset a pending question. Stdlib only.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STATE_PATH = BASE / "self" / "promotion_state.json"

CANDIDATES = [
    {
        "id": "ingestion-benchmark",
        "name": "Benchmark ingestii (async MemoryIndexer)",
        "paths": ["tools/ingestion_benchmark.py"],
        "tests": ["tests/test_memory_indexer_async.py"],
        "promote_map": [("tools/ingestion_benchmark.py", "tools/ingestion_benchmark.py"),
                        ("tests/test_memory_indexer_async.py", "tests/test_memory_indexer_async.py")],
        "keywords": ["benchmark", "ingestion", "ingescji", "memoryindexer", "async"],
    },
    {
        "id": "memory-indexer-core",
        "name": "MemoryIndexer (implementacja + testy jednostkowe)",
        "paths": ["tools/memory_indexer.py", "tests/test_memory_indexer.py"],
        "tests": ["tests/test_memory_indexer.py"],
        "promote_map": [("tools/memory_indexer.py", "tools/memory_indexer.py"),
                        ("tests/test_memory_indexer.py", "tests/test_memory_indexer.py")],
        "keywords": ["memory-indexer-core", "memory indexer", "memoryindexer", "indexer"],
    },
    {
        "id": "lab-thresholds-tests",
        "name": "Testy progowe MemoryIndexer z laba (zachowania progowe)",
        "paths": ["workbench/wren-lab/tests/test_memory_indexer_thresholds.py"],
        "tests": ["workbench/wren-lab/tests/test_memory_indexer_thresholds.py"],
        "promote_map": [("workbench/wren-lab/tests/test_memory_indexer_thresholds.py",
                         "tests/test_memory_indexer_thresholds.py")],
        "keywords": ["lab-thresholds", "thresholds", "progowe", "lab"],
    },
    {
        "id": "data-pipeline-tests",
        "name": "Testy integracyjne potoku danych",
        "paths": ["tests/test_data_pipeline_integration.py"],
        "tests": ["tests/test_data_pipeline_integration.py"],
        "promote_map": [("tests/test_data_pipeline_integration.py", "tests/test_data_pipeline_integration.py")],
        "keywords": ["data-pipeline", "pipeline", "potoku", "danych"],
    },
    {
        "id": "mini-agi-analyzer",
        "name": "Analizator mini-AGI (workbench)",
        "paths": ["workbench/mini_agi_analyzer.py", "workbench/test_self_improvement.py"],
        "tests": ["workbench/test_self_improvement.py"],
        "promote_map": [("workbench/mini_agi_analyzer.py", "tools/mini_agi_analyzer.py"),
                        ("workbench/test_self_improvement.py", "tests/test_self_improvement.py")],
        "keywords": ["mini-agi", "mini agi", "analizator", "samomodyfikacji"],
    },
]


def load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(STATE_PATH)
    except Exception:
        pass


def _entry(state: dict, cid: str) -> dict:
    return (state.get("candidates") or {}).get(cid) or {}


def _set_status(state: dict, cid: str, status: str, note: str = "") -> dict:
    entry = dict(_entry(state, cid))
    entry["status"] = status
    entry["updated_at"] = time.time()
    if note:
        entry["last_note"] = note
    entry.setdefault("history", []).append({"ts": time.time(), "status": status, "note": note})
    entry["history"] = entry["history"][-20:]
    state.setdefault("candidates", {})[cid] = entry
    save_state(state)
    return entry


def _git_tracked(base: Path, rel_paths: list) -> set:
    try:
        proc = subprocess.run(["git", "-C", str(base), "ls-files", "--", *rel_paths],
                              capture_output=True, text=True, timeout=5)
        return {ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()}
    except Exception:
        return set()


def _compiles(path: Path) -> bool:
    try:
        compile(path.read_text(encoding="utf-8", errors="replace"), str(path), "exec")
        return True
    except SyntaxError:
        return False
    except Exception:
        return False


def discover(base: Path = BASE) -> list:
    """Current candidates with existence/tracked/compile facts + status."""
    state = load_state()
    all_paths = [p for c in CANDIDATES for p in c["paths"]]
    tracked = _git_tracked(base, all_paths)
    out = []
    for cand in CANDIDATES:
        files = []
        for rel in cand["paths"]:
            fp = base / rel
            files.append({
                "path": rel,
                "exists": fp.is_file(),
                "tracked": rel in tracked,
                "compiles": _compiles(fp) if fp.is_file() else False,
                "bytes": fp.stat().st_size if fp.is_file() else 0,
            })
        status = _entry(state, cand["id"]).get("status") or (
            "detected" if any(f["exists"] for f in files) else "missing")
        out.append({**cand, "files": files, "status": status})
    return out


def find_candidate(query: str, base: Path = BASE):
    q = (query or "").strip().lower()
    if not q:
        return None
    cands = discover(base)
    for c in cands:
        if q == c["id"]:
            return c
    for c in cands:
        if q in c["id"] or q in c["name"].lower() or any(k in q or q in k for k in c["keywords"]):
            return c
    return None


def pending_permissions() -> list:
    """Candidates currently waiting for the owner's permission."""
    state = load_state()
    result = []
    for cid, entry in (state.get("candidates") or {}).items():
        status = entry.get("status") or ""
        if status.startswith("awaiting_"):
            result.append({"id": cid, "status": status})
    return result


def ask_test(cid: str, base: Path = BASE) -> dict:
    cand = find_candidate(cid, base)
    if cand is None:
        return {"ok": False, "error": f"Nie znam kandydata: {cid}"}
    state = load_state()
    status = _entry(state, cid).get("status") or cand["status"]
    if status not in ("detected", "tested_failed"):
        _hints = {
            "awaiting_promotion_permission": f"test jest już zdany — czekam na zgodę na awans: napisz 'tak, awansuj {cid}'",
            "awaiting_fix_permission": f"czeka na zgodę na poprawkę: napisz 'tak, popraw {cid}'",
            "awaiting_test_permission": f"już czeka na zgodę na test: napisz 'tak, testuj {cid}'",
        }
        _hint = _hints.get(status, "najpierw rozstrzygnij bieżący krok")
        return {"ok": False, "candidate": cand,
                "error": f"'{cid}' ma status {status} — {_hint}."}
    entry = _set_status(state, cid, "awaiting_test_permission",
                        "Agent prosi o zgodę na przetestowanie.")
    return {"ok": True, "candidate": cand, "status": entry["status"]}


def _default_runner(cmd, cwd, env, timeout):
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True,
                              text=True, timeout=timeout, start_new_session=True)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        return -1, f"TIMEOUT po {timeout}s\n{out}"
    except Exception as exc:  # never raise out of the gate
        return -2, f"Błąd uruchamiania testów: {exc}"


def evaluate_candidate(cid: str, base: Path = BASE, timeout: int = 180, runner=None) -> dict:
    """Run the candidate's tests in isolation. Returns verdict facts."""
    cand = find_candidate(cid, base)
    if cand is None:
        return {"ok": False, "error": f"Nie znam kandydata: {cid}"}
    missing = [f["path"] for f in cand["files"] if not f["exists"]]
    syntax_bad = [f["path"] for f in cand["files"] if f["exists"] and not f["compiles"]]
    if missing or syntax_bad:
        return {"ok": False, "candidate_id": cid, "passed": False,
                "summary": (f"Brakuje plików: {missing}. " if missing else "")
                           + (f"Błędy składni: {syntax_bad}." if syntax_bad else ""),
                "output_tail": ""}
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    cmd = [sys.executable, "-m", "pytest", *cand["tests"], "-q", "--tb=line", "-p", "no:cacheprovider"]
    run = runner or _default_runner
    started = time.time()
    rc, out = run(cmd, base, env, timeout)
    tail_lines = [ln for ln in (out or "").splitlines() if ln.strip()]
    return {"ok": True, "candidate_id": cid, "passed": rc == 0, "returncode": rc,
            "duration_s": round(time.time() - started, 1),
            "summary": tail_lines[-1][:300] if tail_lines else "",
            "output_tail": "\n".join(tail_lines[-15:])}


def approve_and_test(cid: str, base: Path = BASE, timeout: int = 180, runner=None) -> dict:
    state = load_state()
    if _entry(state, cid).get("status") != "awaiting_test_permission":
        return {"ok": False, "error": f"'{cid}' nie czeka na zgodę na test (status: {_entry(state, cid).get('status') or 'detected'}). Najpierw: /promote ask-test {cid}"}
    result = evaluate_candidate(cid, base=base, timeout=timeout, runner=runner)
    if not result.get("ok"):
        return result
    status = "tested_ok" if result["passed"] else "tested_failed"
    _set_status(load_state(), cid, status,
                f"Test {'OK' if result['passed'] else 'FAIL'}: {result['summary']}")
    try:
        from tools import lessons_memory as _lm
        _lm.record_from_outcome(f"promotion test {cid}", bool(result["passed"]), "",
                                result.get("summary", ""), source="gate")
    except Exception:
        pass
    result["status"] = status
    return result


def ask_promote(cid: str, base: Path = BASE) -> dict:
    state = load_state()
    if _entry(state, cid).get("status") != "tested_ok":
        return {"ok": False, "error": f"'{cid}' nie ma zdanego testu — awans jest możliwy dopiero po teście OK."}
    entry = _set_status(state, cid, "awaiting_promotion_permission",
                        "Agent prosi o zgodę na awans do głównego kodu.")
    return {"ok": True, "candidate": find_candidate(cid, base), "status": entry["status"]}


def approve_promote(cid: str, base: Path = BASE) -> dict:
    state = load_state()
    if _entry(state, cid).get("status") != "awaiting_promotion_permission":
        return {"ok": False, "error": f"'{cid}' nie czeka na zgodę na awans."}
    cand = find_candidate(cid, base)
    copied = []
    for src_rel, dst_rel in cand["promote_map"]:
        src = base / src_rel
        dst = base / dst_rel
        if not src.is_file():
            return {"ok": False, "error": f"Brak pliku źródłowego: {src_rel}"}
        if src.resolve() != dst.resolve():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(f"{src_rel} -> {dst_rel}")
        else:
            copied.append(f"{src_rel} (już we właściwym miejscu)")
    entry = _set_status(load_state(), cid, "promoted",
                        "Awans zatwierdzony przez użytkownika: " + "; ".join(copied))
    try:
        from tools import lessons_memory as _lm
        _lm.record_from_outcome(f"promotion promoted {cid}", True, "",
                                "; ".join(copied), source="gate")
    except Exception:
        pass
    return {"ok": True, "candidate": cand, "copied": copied, "status": entry["status"]}


def ask_fix(cid: str, base: Path = BASE) -> dict:
    state = load_state()
    if _entry(state, cid).get("status") != "tested_failed":
        return {"ok": False, "error": f"'{cid}' nie ma testu z błędami do poprawy."}
    entry = _set_status(state, cid, "awaiting_fix_permission",
                        "Agent prosi o zgodę na poprawkę i ponowny test.")
    return {"ok": True, "candidate": find_candidate(cid, base), "status": entry["status"]}


def cancel_pending(cid: str) -> dict:
    """User declined the pending step in chat: roll the candidate back
    to the last stable status so it can be asked about again later."""
    state = load_state()
    status = _entry(state, cid).get("status") or ""
    back = {
        "awaiting_test_permission": "detected",
        "awaiting_promotion_permission": "tested_ok",
        "awaiting_fix_permission": "tested_failed",
    }.get(status)
    if not back:
        return {"ok": False, "error": f"'{cid}' nie czeka na żadną zgodę (status: {status or 'detected'})."}
    entry = _set_status(state, cid, back, "Anulowano przez użytkownika w czacie.")
    return {"ok": True, "status": entry["status"]}


def approve_and_fix(cid: str, fix_fn=None, base: Path = BASE, timeout: int = 180, runner=None) -> dict:
    state = load_state()
    if _entry(state, cid).get("status") != "awaiting_fix_permission":
        return {"ok": False, "error": f"'{cid}' nie czeka na zgodę na poprawkę."}
    note = ""
    if fix_fn is not None:
        note = str(fix_fn(cid) or "")
    # After a fix attempt the candidate goes straight back to testing.
    _set_status(load_state(), cid, "awaiting_test_permission", "Poprawka wykonana, ponowny test.")
    result = approve_and_test(cid, base=base, timeout=timeout, runner=runner)
    result["fix_note"] = note
    return result


def render_list(base: Path = BASE) -> str:
    lines = ["Kandydaci bramki awansu (workbench/WIP -> główny kod):"]
    for cand in discover(base):
        files_txt = "; ".join(
            f"{f['path']} ({'tracked' if f['tracked'] else 'nietrackowane'}, "
            f"{'składnia OK' if f['compiles'] else 'BŁĄD SKŁADNI' if f['exists'] else 'BRAK'})"
            for f in cand["files"])
        lines.append(f"- {cand['id']} [{cand['status']}]: {cand['name']}")
        lines.append(f"  pliki: {files_txt}")
    pending = pending_permissions()
    if pending:
        lines.append("Czeka na Twoją decyzję: " + ", ".join(
            f"{p['id']} ({p['status']})" for p in pending)
            + " — odpowiedz np. „tak, testuj <id>”.")
    else:
        lines.append("Nic nie czeka na decyzję. Aby przetestować kandydata: `/promote ask-test <id>` — najpierw zapytam Cię o zgodę.")
    return "\n".join(lines)


def render_eval(cid: str, result: dict) -> str:
    cand = find_candidate(cid)
    name = cand["name"] if cand else cid
    if not result.get("ok"):
        return f"Bramka awansu — {name} ({cid}):\n- {result.get('error') or result.get('summary') or 'brak wyniku'}"
    verdict = "TEST OK" if result["passed"] else "TEST FAIL"
    lines = [f"Bramka awansu — {name} ({cid}): {verdict} ({result.get('duration_s')}s)",
             f"- Wynik: {result.get('summary') or 'brak podsumowania'}"]
    if result["passed"]:
        lines.append("- Następny krok: jeśli chcesz awansować to do głównego kodu, napisz „tak, awansuj "
                     f"{cid}” — najpierw zadam osobne pytanie o zgodę.")
    else:
        lines.append("- Co nie działa: szczegóły poniżej. Proponowana poprawka: naprawić wskazane błędy "
                     f"i ponowić test — napisz „tak, popraw {cid}”, a najpierw potwierdzę zakres.")
        if result.get("output_tail"):
            lines.append("Ostatnie linie testów:\n" + result["output_tail"])
    return "\n".join(lines)
