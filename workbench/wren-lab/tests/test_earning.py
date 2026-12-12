"""Tests for Stage 5 S2: the earning record (tools/earning.py)
— levels 0-5 as a record, never a gate, and the code-checked
verdict for "was this run clean?".

Every function takes base= (tmp_path) so tests never touch
the real self/job_trust.json.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import earning
from tools import permissions as perm


def _clean_runs(job_type, n, base):
    for _ in range(n):
        perm.record_run(job_type, True, base=base)


def _report(**kw):
    rep = {"failed": 0, "refused": 0, "error": None,
           "date": "2026-11-12", "lines": []}
    rep.update(kw)
    return rep


def _done_line(text, note):
    return {"text": text, "status": "done", "tool": "executor",
            "note": note}


def test_levels_climb_the_ladder(tmp_path):
    base = tmp_path
    assert earning.level_for("morning-briefing", base=base) == 0
    _clean_runs("morning-briefing", 3, base)
    assert earning.level_for("morning-briefing", base=base) == 1
    _clean_runs("morning-briefing", 7, base)  # 10 clean in a row
    assert earning.level_for("morning-briefing", base=base) == 2
    assert earning.level_name(2) == "2 — dry-run/shadow"


def test_candidate_with_ten_clean_is_level_three(tmp_path):
    base = tmp_path
    perm.register_level3_candidate("morning-briefing", base=base)
    assert earning.level_for("morning-briefing", base=base) == 0
    _clean_runs("morning-briefing", 10, base)
    assert earning.level_for("morning-briefing", base=base) == 3
    assert earning.level_name(3) == "3 — bounded unattended"


def test_month_is_only_the_owners_word(tmp_path):
    base = tmp_path
    perm.register_level3_candidate("morning-briefing", base=base)
    _clean_runs("morning-briefing", 10, base)
    # Code never declares the month done on its own: level 3
    # even with the runs, until the owner records it.
    assert earning.level_for("morning-briefing", base=base) == 3
    # A non-candidate cannot have a month recorded at all.
    r = earning.record_month_done("other-job", "done", base=base)
    assert not r["ok"]
    r = earning.record_month_done(
        "morning-briefing", "A month of clean runs, checked them.",
        base=base)
    assert r["ok"] and r["level"] == 4
    assert earning.level_for("morning-briefing", base=base) == 4


def test_remote_trigger_is_level_five(tmp_path):
    base = tmp_path
    perm.register_level3_candidate("morning-briefing", base=base)
    _clean_runs("morning-briefing", 10, base)
    earning.record_month_done("morning-briefing", "done", base=base)
    assert earning.level_for("morning-briefing", base=base) == 4
    r = earning.record_remote_run("morning-briefing", True, base=base)
    assert r["ok"] and r["level"] == 5
    # A dirty remote run drops it back to 4.
    earning.record_remote_run("morning-briefing", False, base=base)
    assert earning.level_for("morning-briefing", base=base) == 4


def test_dirty_run_resets_the_streak(tmp_path):
    base = tmp_path
    _clean_runs("morning-briefing", 9, base)
    perm.record_run("morning-briefing", False, base=base)
    assert earning.level_for("morning-briefing", base=base) == 1
    assert perm.trust_status("morning-briefing", base=base)[
        "clean_runs"] == 0


def test_level_grants_nothing(tmp_path):
    # The level is a record, never a gate: a level-0 type still
    # runs unattended when the switch is ON, and a level-4 type
    # still asks when it is OFF. resolve() is untouched.
    # V40.10: the costly action here is "delete", not "buy" —
    # "buy" is now a money action and routes to the money door
    # (which asks when the money switch is off or the amount
    # is unverified), so it can no longer test the level
    # premise. The level still never gates either way.
    base = tmp_path
    _clean_runs("morning-briefing", 10, base)
    perm.register_level3_candidate("morning-briefing", base=base)
    earning.record_month_done("morning-briefing", "done", base=base)
    assert earning.level_for("morning-briefing", base=base) == 4
    # A costly action: the unattended switch decides, never the
    # level. (A free "brain" action is allowed either way — the
    # gate only asks about things that could cost something.)
    on = {"master": True,
          "automation": True, "unattended": True}
    verdict = perm.resolve(
        {"tool": "delete", "text": "delete the file"},
        job_id="j1", switches=on, base=base,
        job_type="morning-briefing")
    assert verdict["verdict"] == "allow"
    # And a level-0 type with the switch ON is allowed too —
    # earned or not (Bunny, Nov 11 ~23:57).
    verdict = perm.resolve(
        {"tool": "delete", "text": "delete the draft"},
        job_id="j2", switches=on, base=base, job_type="brand-new")
    assert verdict["verdict"] == "allow"
    assert earning.level_for("brand-new", base=base) == 0
    # Switch OFF: the level-4 type asks like any other.
    off = dict(on, unattended=False)
    verdict = perm.resolve(
        {"tool": "delete", "text": "delete the file"},
        job_id="j3", switches=off, base=base,
        job_type="morning-briefing")
    assert verdict["verdict"] == "ask"


def test_trust_status_carries_the_level(tmp_path):
    base = tmp_path
    _clean_runs("morning-briefing", 4, base)
    status = perm.trust_status("morning-briefing", base=base)
    assert status["level"] == 1
    assert status["clean_runs"] == 4
    assert status["graduated"] is False  # resolve() reads this only


def test_verdict_clean_and_dirty_basics(tmp_path):
    assert earning.verdict_for(_report())["clean"] is True
    assert earning.verdict_for(
        _report(failed=2))["clean"] is False
    assert earning.verdict_for(
        _report(refused=1))["clean"] is False
    assert earning.verdict_for(
        _report(error="boom"))["clean"] is False
    v = earning.verdict_for(_report(failed=2, refused=1))
    assert len(v["reasons"]) == 2


def test_verdict_missing_read_back(tmp_path):
    rep = _report(lines=[
        _done_line("Open the shop list",
                   "done — ran, but I could not verify the result "
                   "(nothing came back) — counting it as failed.")])
    # The engine already counts that as failed; the verdict
    # also catches the note on a "done" line, belt and braces.
    v = earning.verdict_for(rep)
    assert v["clean"] is False
    assert any("read back" in r for r in v["reasons"])


def test_verdict_wrong_folder_and_wrong_file(tmp_path):
    step = "Save the summary in the shop folder as summary.txt"
    job = {"steps": [{"text": step}]}
    # Right folder, right file: clean.
    rep = _report(lines=[_done_line(
        step, "done — verified: shop/summary.txt was written "
              "under the project.")])
    assert earning.verdict_for(rep, job)["clean"] is True
    # Wrong folder: the note names archive/, the step said shop.
    rep = _report(lines=[_done_line(
        step, "done — verified: archive/summary.txt was written "
              "under the project.")])
    v = earning.verdict_for(rep, job)
    assert v["clean"] is False
    assert any("shop" in r and "folder" in r for r in v["reasons"])
    # Wrong file: right folder, told report.txt, wrote notes.txt.
    step2 = "Save the report as report.txt in the shop folder"
    job2 = {"steps": [{"text": step2}]}
    rep = _report(lines=[_done_line(
        step2, "done — verified: shop/notes.txt was written "
               "under the project.")])
    v = earning.verdict_for(rep, job2)
    assert v["clean"] is False
    assert any("report.txt" in r for r in v["reasons"])
    # No evidence either way: the checks do not apply.
    rep = _report(lines=[_done_line(
        "Open the shop list", "done — verified: list is open.")])
    assert earning.verdict_for(rep, {})["clean"] is True


def test_verdict_owner_correction_afterwards(tmp_path):
    job = {"steps": [{"text": "Save the summary in the shop "
                              "folder as summary.txt"}]}
    rep = _report(lines=[_done_line(
        "Save the summary in the shop folder as summary.txt",
        "done — verified: shop/summary.txt was written under "
        "the project.")])
    assert earning.verdict_for(rep, job)["clean"] is True
    corrections = [{"raw_clause": "no, the summary goes in the "
                                 "shop folder, not the archive",
                    "target": "", "date": "2026-11-12"}]
    v = earning.verdict_for(rep, job, corrections=corrections)
    assert v["clean"] is False
    assert any("had to correct" in r for r in v["reasons"])
    # A correction from BEFORE the run does not count.
    old = [dict(corrections[0], date="2026-11-01")]
    assert earning.verdict_for(rep, job, corrections=old)[
        "clean"] is True
    # An unrelated correction does not count either.
    other = [{"raw_clause": "the cat is called Miso",
              "target": "", "date": "2026-11-12"}]
    assert earning.verdict_for(rep, job, corrections=other)[
        "clean"] is True


def test_note_job_report_uses_the_verdict(tmp_path):
    base = tmp_path
    job = {"id": "job-1", "project": "perm-test",
           "steps": [{"text": "Open the shop list"}]}
    # A clean run still records clean, as before.
    out = perm.note_job_report(_report(), job, base=base)
    assert out["clean"] is True
    assert perm.trust_status("perm-test", base=base)["clean_runs"] == 1
    # A run whose done line could not be read back is NOT clean
    # now — the streak resets instead of growing.
    rep = _report(lines=[_done_line(
        "Open the shop list",
        "done — ran, but I could not verify the result.")])
    out = perm.note_job_report(rep, job, base=base)
    assert out["clean"] is False
    assert perm.trust_status("perm-test", base=base)["clean_runs"] == 0


def test_revocation_keeps_counts_and_shows(tmp_path):
    base = tmp_path
    _clean_runs("morning-briefing", 10, base)
    assert earning.level_for("morning-briefing", base=base) == 2
    r = perm.revoke_graduation("morning-briefing", base=base,
                               reason="deliberate test")
    assert r["ok"]
    levels = earning.all_levels(base)
    assert levels["morning-briefing"]["revoked"] is True
    assert levels["morning-briefing"]["level"] == 2  # counts kept
    assert "REVOKED" in earning.levels_text(base)
    r = perm.unrevoke_graduation("morning-briefing", base=base)
    assert r["ok"]
    assert earning.all_levels(base)["morning-briefing"][
        "revoked"] is False


def test_levels_text_says_it_grants_nothing(tmp_path):
    base = tmp_path
    assert "never a gate" in earning.levels_text(base)
    _clean_runs("morning-briefing", 2, base)
    text = earning.levels_text(base)
    assert "morning-briefing" in text
    assert "1 — watched" in text
    assert "2 run(s), 2 clean in a row" in text
