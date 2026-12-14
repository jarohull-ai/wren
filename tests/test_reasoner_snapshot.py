from __future__ import annotations

from pathlib import Path

from tools.reasoner_snapshot import refresh_snapshot


def test_refresh_replaces_only_allowlisted_runtime_facts(tmp_path: Path):
    base = tmp_path / "wren"
    target = base / "self" / "active_plan.md"
    target.parent.mkdir(parents=True)
    target.write_text("plan\n", encoding="utf-8")
    snapshot = base / "self" / "reasoner" / "knowledge.snapshot"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text(
        '(fact :id "keep" :subject "x" :relation "other" :object "y" :source "fixture")\n'
        '(fact :id "old" :subject "wren" :relation "file-exists" :object "self/active_plan.md" :source "runtime-stat")\n',
        encoding="utf-8",
    )

    facts = refresh_snapshot(snapshot=snapshot, base=base)
    content = snapshot.read_text(encoding="utf-8")

    assert len(facts) == 2
    assert ':id "keep"' in content
    assert ':id "old"' not in content
    assert ':relation "file-exists"' in content
    assert ':relation "file-readable"' in content
    assert '(rule :id "runtime-plan-ready-rule"' in content
    assert '(fact :id "runtime-plan-ready"' not in content
    assert not snapshot.with_name("knowledge.snapshot.tmp").exists()
