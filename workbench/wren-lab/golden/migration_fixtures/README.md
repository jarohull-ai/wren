# Migration fixtures (Stage 4 S1)

A snapshot of a realistic store, taken BEFORE a migration
— built by `generate_fixtures.py` through the real paths
(`learn_turn` / `correct`), never hand-written rows.

## What is in the snapshot

- **People book** (`people_before.json`): 5 people — Nadia (neighbour), Tomas (uncle), Iris (cousin), Bell (librarian), Sana (friend).
- **Live facts** (9 rows): goats, rye bread, bicycles, plum jam, cello, old maps, tomatoes, green tea, and the change of mind below ("don't like oat cakes anymore").
- **A superseded value**: "I like oat cakes." (2025-03-01) corrected to "I don't like oat cakes anymore." (2026-06-01) — the old row stays with a valid_to window.
- **A forgotten topic**: "Sana keeps bees." taught then forgotten — 1 hidden row(s) + 1 hidden-topic marker(s). Both must survive a migration, and the fact must stay hidden after it.

## What the harness asserts

`tools/golden_suite.py: run_migration_fixture` loads these
files, runs them through each migration (JSON -> SQLite,
backup -> restore, JSON round-trip) and asserts zero lost
facts: the same rows, the same content hash, and
`verify()` reporting no lost rows. A planted loss — a row
dropped from the migrated store — must fail the check.
