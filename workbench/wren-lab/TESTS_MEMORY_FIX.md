# Memory fix — Wren V2 pc (2026-11-07)

## What Bunny asked

"Make sure the memory can hold on to the information it learned when
you switched models and still use it later."

## What was wrong

`memory add` wrote to the legacy flat file (`self/memory.json`), but
`memory search` reads the forever store (`self/memories.json`). The
migration between the two ran exactly once (Phase 8), guarded by a
flag — so anything added to the legacy file AFTER that import was
invisible to search forever. Proven live: `memory add` printed
"remembered", then `memory search` answered "I don't know — nothing
relevant stored." The real tree had one stranded row already (a name
fact written after the migration).

The memory itself was never at risk from a model switch — memories
live in plain files under `self/`, brains live in `models/`, and the
two never touch. What was broken was the *add* path, not the switch.

## The fix

- `memory add` now writes to the forever store (`store_row`, same
  importance/confidence values as the migration), so an added memory
  is searchable immediately.
- The migration is idempotent per row now, not per flag: a legacy row
  written after an earlier import is still picked up, and exact
  duplicates are skipped. `memory search` / `cold` / `verify` / `list`
  heal stranded rows on read.
- `memory list` now lists the forever store's live rows instead of
  dumping the frozen legacy file.
- `status` now says `memory file: self/memories.json (forever store)`.
- The end-of-day review now notices "Open loop:" rows from the
  forever store too, not just the legacy file's loops.

## Proof

- Full suite: 193 tests, 0 failures (was 189; +1 migration test, +3
  CLI integration tests). Includes `test_memory_survives_brain_change`:
  learn with NO brain on disk, find it; bring the 1B brain in, find
  it again.
- Live proof from the packaged zip (clean copy): `memory add` then
  `memory search` finds it; with the 1B model present `brain status`
  shows it and search still finds the memory.
- One test fix along the way: the brain-change test copies the 807 MB
  model, which does not fit in /tmp here — it now uses a temp dir
  under the workspace instead.
