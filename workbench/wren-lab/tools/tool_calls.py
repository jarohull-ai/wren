"""The Stage 1 tool-call verification test (audit gap 2).

The steps engine asks the brain to draft a plan whose steps name
their tool ("Search for fence prices (tool: search)"), and the
plan only works when the model picks the right tool in the right
format. This module proves it, with 10 fixed tasks — one per
tool the engine knows — and a strict rule: a case passes only
when the draft ITSELF names the expected tool. A tool the step
classifier guessed, or an invented name normalised to "brain",
does not count (see the "explicit" flag in
tools/steps_engine.parse_plan_text).

``verify_tool_calls`` runs the cases through
steps_engine.draft_plan. With no draft_fn it uses the real brain;
with a draft_fn (the tests) it uses the canned draft. It never
raises — a case that cannot be drafted is a failed case with
the plain reason, not a crash.

Grammar-constrained decoding (GBNF) is the fix the live 1B
check proved necessary: without it the 1B named no tool at
all in most drafts (2 of 10). With the grammar (3 to 7
numbered lines, each naming a known tool) and temperature 0,
every draft is well-formed. Measured 2026-11-11: 1B passes
8 of 10 (the misses are the near-synonym pairs
wiring/schematic and needs/search — a 1B choice limit);
3B passes 10 of 10. Production plan drafts route to the 8B,
and the owner reviews every plan before anything runs.
"""

from tools import steps_engine as eng

# 10 fixed-schema calls: one per tool the engine knows. Each
# task is worded so the expected tool is the plainly right one,
# and none of them is a needs-you step (nothing here buys,
# posts, sends, logs in, or controls another app).
TOOL_CALL_CASES = (
    {"task": "Search for fence prices",
     "tool": "search"},
    {"task": "Open the fence quote page",
     "tool": "open"},
    {"task": "Download the chicken coop manual",
     "tool": "download"},
    {"task": "Work out how much 12 fence panels at $45 each cost",
     "tool": "calculator"},
    {"task": "What did I say about the fence last week?",
     "tool": "memory"},
    {"task": "Draw a wiring diagram for the shed lights",
     "tool": "wiring"},
    {"task": "What do I need to build a chicken coop?",
     "tool": "needs"},
    {"task": "Write a letter to the council about the fence",
     "tool": "brain"},
    {"task": "Open the browser to the hardware store",
     "tool": "browser"},
    {"task": "Draw a schematic for the solar panel hookup",
     "tool": "schematic"},
)


def verify_tool_calls(draft_fn=None, cases=None, models_dir=None):
    """Run the fixed tool-call cases. Returns a report dict:

    {"ok": bool, "passed": int, "total": int,
     "results": [{"task", "expected", "passed", "tools",
                  "explicit_tools", "steps", "reason"}]}.

    ``draft_fn`` is the test hook (see steps_engine.draft_plan);
    None means the real brain. ``models_dir`` restricts the
    real brain to the models in that directory (the live 1B
    check points it at a directory holding only the 1B file).
    Never raises.
    """
    cases = cases if cases is not None else TOOL_CALL_CASES
    results = []
    for case in cases:
        task = case.get("task") or ""
        expected = case.get("tool") or ""
        try:
            job, err = eng.draft_plan(task, draft_fn=draft_fn,
                                      models_dir=models_dir)
        except Exception as e:
            job, err = None, ("the plan draft raised (%s)"
                              % e.__class__.__name__)
        if err or job is None:
            results.append({
                "task": task, "expected": expected, "passed": False,
                "tools": [], "explicit_tools": [], "steps": 0,
                "reason": err or "no plan came back"})
            continue
        steps = job.get("steps") or []
        tools = [s.get("tool") for s in steps]
        explicit = [s.get("tool") for s in steps
                    if s.get("explicit")]
        if expected in explicit:
            results.append({
                "task": task, "expected": expected, "passed": True,
                "tools": tools, "explicit_tools": explicit,
                "steps": len(steps), "reason": ""})
        else:
            if explicit:
                reason = ("the draft named %s, never %s"
                          % (", ".join(explicit), expected))
            elif tools:
                reason = ("the draft named no tool at all — the "
                          "tools came from the classifier (%s)"
                          % ", ".join(tools))
            else:
                reason = "the draft came back with no steps"
            results.append({
                "task": task, "expected": expected, "passed": False,
                "tools": tools, "explicit_tools": explicit,
                "steps": len(steps), "reason": reason})
    passed = sum(1 for r in results if r["passed"])
    return {"ok": passed == len(results), "passed": passed,
            "total": len(results), "results": results}


def format_report(report):
    """The verification report in plain words, one line per
    case, for the log and the owner."""
    lines = ["Tool-call verification: %d of %d passed."
             % (report.get("passed", 0), report.get("total", 0))]
    for r in report.get("results") or []:
        if r.get("passed"):
            lines.append("  PASS %r -> %s"
                         % (r["task"], r["expected"]))
        else:
            lines.append("  FAIL %r -> expected %s (%s)"
                         % (r["task"], r["expected"],
                            r.get("reason") or "no reason"))
    return "\n".join(lines)
