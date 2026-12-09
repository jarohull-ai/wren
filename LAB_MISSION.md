# Wren Local Lab Mission (`workbench/wren-lab/`, branch `wren/lab-exp-01`)

## Strict Sandbox Rules
1. **Work ONLY inside `workbench/wren-lab/`** — NEVER edit files in the parent live Wren directory (`~/Work/wren/`).
2. **100% Local Only** — this sandbox repo has NO git remote; NEVER try to add remotes, push to GitHub, use `sudo`, `pacman`, or touch credentials.
3. **Test Gate (`pytest`)** — every code change MUST be verified with `workbench/wren-lab/.venv/bin/pytest -q` before making a local `git commit` on branch `wren/lab-exp-01`.
4. **Log Real Evidence** — record design choices, benchmark metrics, and test results in `workbench/wren-lab/EXPERIMENTS.md`.

## Engineering Goal: Self-Reflective Episodic Memory Consolidator
Design, implement, test, and benchmark a standalone, stdlib-only mini-AGI memory consolidation module inside this sandbox copy of Wren:

1. **Module:** `tools/episodic_consolidator.py`
   - Compatible with Wren's `self/memories.json` schema (`{"schema_version": 1, "rows": [...]}`).
   - Near-duplicate detection & safe merging (preserving highest importance/confidence and provenance).
   - Contradiction flagging (detecting opposing polarity/negation on the same topic/subject without silently deleting facts).
   - Time-based importance decay & tier promotion/demotion (`hot` / `warm` / `cold`) + episodic-to-semantic summary extraction.
   - Safe atomic JSON I/O (never raises on missing/corrupt files).
2. **Unit Tests:** `tests/test_episodic_consolidator.py`
   - Thorough tests covering deduplication, contradiction detection, decay, corrupted/empty input, and atomic round-trip persistence.
3. **Benchmark:** `bench_memory.py`
   - Generates a realistic 200-entry noisy synthetic memory store (duplicates, contradictions, stale items, key facts), runs consolidation, and prints measurable metrics (compression ratio, contradiction recall, latency ms, precision).
4. **Report:** `EXPERIMENTS.md`
   - Concise engineering write-up of architecture, real benchmark numbers, edge cases found, and concrete next ideas for Wren's memory engine.
5. **Next Milestones:** Once all 5 initial items are `[x]` and all tests pass, expand with a second milestone (e.g., adaptive curiosity/goal prioritizer or lightweight local benchmark harness) following the exact same test-gated local commit discipline.
