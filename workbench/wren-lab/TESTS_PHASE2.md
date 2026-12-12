# Phase 2 tests — live, 2026-11-03 (this sandbox)

Sandbox hardware measured by the router: 7.7 GB RAM -> tier "small".
That is the sandbox, NOT Bunny's phone (3.4 GB) or T430. Tiers in
MODEL_GUIDE.md are per-machine; the router measures the machine it
is actually on, every time it runs.

## Router, no brain on disk (honest default)
- `python3 main.py status` -> all slots "NO BRAIN LOADED — rule tools only".
- `python3 main.py brain list` -> brain: dolphin-8b -> dolphin-3b -> dolphin-1b;
  coder: qwen-coder-14b -> qwen-coder-7b -> dolphin-8b -> dolphin-3b;
  reasoner: r1-14b -> r1-7b -> dolphin-8b; security: dolphin-cyber-8b ->
  dolphin-8b -> dolphin-3b; vision: qwen2vl-7b.
- `python3 main.py brain route --task code` -> slot coder, model null,
  fallback chain listed, status "NO BRAIN LOADED ... rule tools only".
- `python3 main.py brain route --task chemistry` -> slot brain (chemistry
  truth is RDKit/rule tools, NOT an LLM — see MODEL_GUIDE §5), model null.
- `python3 main.py brain generate --task chat` -> exit 1, error text
  "NO BRAIN LOADED ...", NO fake reply generated. This is the test
  that matters most: a missing brain must never produce fake text.

## GGUF header detection (in /tmp, NOT in models/)
- A file with GGUF magic + version 3, 100 tensors, 20 metadata entries
  -> header ok True. A file with bad magic -> "not a GGUF file".
  A missing file -> "file not found".
- A 124-byte file with a valid GGUF header does NOT route: the router
  also requires at least half the expected Q4 size, so a header-only
  fake falls back to "NO BRAIN LOADED". Header magic is necessary,
  not sufficient — this check exists because of that test.

## Private Mode kill (brain commands included)
- With private_mode True in self/switches.json:
  `brain route` and `tool physics projectile` both print
  "Private Mode is ON — everything stops, nothing is written." and exit 1.
- Switches restored to private_mode False afterwards, verified.

## Starter checklist, re-run in Phase 2 (no regressions)
- physics projectile 20 m/s @ 45° -> range 40.7886 m, time 2.8842 s,
  max height 10.1972 m, model "no air drag".
- chemistry molar-mass H2O -> 18.015 g/mol.
- engineering ohms 12 V / 4 ohm -> 3.0 A, 36.0 W.
- security check example.com -> refused (not in ALLOWED_TARGETS.txt),
  no probe sent. (Exit code of the tool wrapper was 0 because the
  refusal itself is a successful gate result; the refusal is in the
  output, plainly.)
- memory add/list worked, test fact added then removed afterwards,
  so Bunny's copy starts clean. workbench `ls` allowed, returncode 0.

## What was NOT run (plainly)
- NO real GGUF model was run in this sandbox. No llama.cpp / Ollama
  runner is wired yet (brain.generate says so). Any claim that a
  model "generated" text here would be false.
- NO RDKit / FreeCAD / KiCad / Kali tool was run here (same as Phase 1).
- Speed classes in MODEL_GUIDE.md are classes, not measured tok/s on
  Bunny's machines. Measuring tok/s on her phone/T430 is a future,
  on-device step — it cannot be done honestly from this sandbox.
