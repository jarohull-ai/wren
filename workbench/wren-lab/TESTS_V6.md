# Wren V6 — tests and proofs

V6 (2026-11-08) on top of the shipped V5 base. All six features
are in both the command line and the window, except the avatar
picture, which is window-only. The V5 features (avatar,
hands-free, slots tree, research, task-list runner,
why-reasoning) all still work — the full suite covers them.

## New tests

| File | Tests | What it proves |
| --- | --- | --- |
| `tests/test_tracker.py` | 13 | Deadlines add/list/due/overdue/done, malformed lines kept verbatim, reminders quiet and blocked by Private Mode / master off. |
| `tests/test_work_backup.py` | 13 | Backup scope (work only — never models/Vosk/wheels/switches), rotation keeps last 7, restore says what it would overwrite first, daily check fires once a day. |
| `tests/test_vector_search.py` | 20 | Key proof: stored "I hate mornings", queried "getting up at dawn is miserable" (zero shared words) — keyword search returns nothing, smart search finds it top. Cache reuse, tier caps, corrupt model refused, broken embedder falls back keyword-only. |
| `tests/test_voice_notes.py` | 35 | "remember this: ..." stores a voice-note row, "what did I note?" lists it, later-topic recall carries the "From a voice note on <date>" wording. |
| `tests/test_finance.py` | 44 | Compound interest, loan payments, savings goals, budgets, conversions — Decimal maths checked against hand-computed figures (loan 20000 @ 6% / 5y = $386.66/mo; compound 1000 @ 5% / 10y = $1,647.01). No income/outgo tracker exists. |
| `tests/test_watch_learn.py` | 44 | Event-stream recording, typed steps, file round-trips, needs-you gate (replay stops before a buy/post/send/login step, 0 engine calls), window mismatch stop, stop mid-replay, Private Mode mid-replay. Headless only — no real screen/keyboard here. |

Full suite at packaging: **955 passed, 20 skipped, 0 failed**
(staging run, from the zip's own tree).

## Live proofs (clean copy of the zip)

- `tracker add/list/due/overdue/reminders` — all work; the
  daily-check hook backs up on first invocation.
- `backup now/status/list` — backup made, listed, status shows
  last/next.
- `notes add/list/search`, `talk "remember this: ..."` and
  `talk "what did I note?"` — both store and list.
- `finance "loan 20000 at 6% for 5 years"` → $386.66/month,
  labelled ESTIMATE; budget file totals.
- `memory search --smart` with the MiniLM embedder — finds the
  paraphrase row keyword search misses.
- `watch record` (typed steps) + `watch replay` with a fake
  engine — 2 steps done; needs-you procedure stops before
  step 1.
- GUI under Xvfb: Projects deadlines + backup status (scrollable),
  Memory smart toggle + voice-notes list (button fits at default
  width), Tools finance + watch panels, hands-free 5s/7s and
  avatar size still working.

## Honestly unproven (needs the owner's real PC)

- Spoken "remember this" end to end on a real mic (unit-level
  only — the hands-free and listen loops check the phrase, the
  transcription of the phrase itself is unproven).
- Real pynput/pyautogui record/replay — neither is installed
  here and neither is vendored; `pip install pynput pyautogui`
  on the PC, then record/replay one throwaway task.
- Weak-hardware timing (embedder start, first smart search) —
  desktop sandbox only; tier caps are RAM-derived, not
  timing-derived.
- Smart search ranks by the fused score (relevance + importance
  + frequency + confidence), not raw cosine — a fresh
  high-importance note can outrank the paraphrase match. Found,
  not always top.
- Vision-based step understanding is NOT built (see
  `RESEARCH_WATCH_LEARN.md` in the source tree): the smallest
  honest vision model needs minutes per look on this hardware.
  Recording + replaying steps is what ships.
