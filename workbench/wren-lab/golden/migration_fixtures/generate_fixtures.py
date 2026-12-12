"""Generate the migration fixtures (Stage 4 S1).

A migration fixture is a snapshot of a realistic store taken
BEFORE a migration: live facts, a superseded value with its
valid_to window, a forgotten topic (hidden rows + marker), and
a full people book — built through the real paths (learn_turn
/ correct), never hand-written rows, so the snapshot is what a
real week's use leaves behind.

Run from the tree root: ``python3
golden/migration_fixtures/generate_fixtures.py``. It writes:
- ``store_before.json`` — the memories store (fm.save_memories
  shape: {"rows": [...], ...})
- ``people_before.json`` — the people book
- ``README.md`` — what is in the snapshot, in plain words

The harness (tools/golden_suite.py: run_migration_fixture)
loads these files, runs them through each migration
(json -> SQLite, backup -> restore, JSON round-trip) and
asserts zero lost facts: same rows, same content hash, and
verify() reporting no lost rows. A planted loss (a row
dropped from the migrated store) must fail the check — that
is what the tests in tests/test_golden_suite.py assert.
"""

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE))

from tools import forever_memory as fm

OUT = Path(__file__).resolve().parent

PEOPLE = [
    ("Nadia", "neighbour"),
    ("Tomas", "uncle"),
    ("Iris", "cousin"),
    ("Bell", "librarian"),
    ("Sana", "friend"),
]

LIVE_FACTS = [
    ("2026-11-02", "Nadia keeps goats."),
    ("2026-11-02", "Nadia likes rye bread."),
    ("2026-11-02", "Tomas fixes bicycles."),
    ("2026-11-02", "Tomas likes plum jam."),
    ("2026-11-03", "Iris plays the cello."),
    ("2026-11-03", "Bell collects old maps."),
    ("2026-11-03", "Sana grows tomatoes."),
    ("2026-11-04", "Sana likes green tea."),
]

# A change of mind: oat cakes liked, then not liked any more.
# The old row stays with a valid_to window; the new row is live.
# Oat cakes are used on purpose: no other fact in the snapshot
# mentions them, so the correction supersedes exactly one row.
SUPERSEDE = ("2025-03-01", "I like oat cakes.",
             "2026-06-01", "I don't like oat cakes anymore.")

# A forgotten topic: taught, then forgotten. The fact hides
# and a hidden-topic marker is recorded — both must survive
# a migration, and the fact must stay hidden after it.
FORGOTTEN = ("2026-11-05", "Sana keeps bees.", "forget bees")


def build():
    """The snapshot store + people book, via the real paths."""
    store = fm.empty_store()
    people = {"people": {}}
    log = {"entries": []}
    for name, note in PEOPLE:
        fm.remember_person(people, name, note)
    for date, turn in LIVE_FACTS:
        r = fm.learn_turn(store, turn, speaker="owner", date=date,
                          people=people, log=log)
        assert r.get("stored") is not None, "setup stored nothing: %r" % turn
    # The supersede chain, taught the way the talk path teaches it.
    r = fm.learn_turn(store, SUPERSEDE[1], speaker="owner",
                      date=SUPERSEDE[0], people=people, log=log)
    assert r.get("stored") is not None, "supersede setup stored nothing"
    res = fm.correct(store, SUPERSEDE[3], speaker="owner",
                     date=SUPERSEDE[2], people=people, log=log)
    assert res.get("changed"), "supersede correction changed nothing"
    # The forgotten topic.
    r = fm.learn_turn(store, FORGOTTEN[1], speaker="owner",
                      date=FORGOTTEN[0], people=people, log=log)
    assert r.get("stored") is not None, "forgotten setup stored nothing"
    res = fm.correct(store, FORGOTTEN[2], date=FORGOTTEN[0], log=log,
                     people=people)
    assert res.get("changed"), "forget changed nothing"
    return store, people


def main():
    store, people = build()
    live = [r for r in store["rows"] if r["status"] == "live"]
    live_facts = [r for r in live
                  if not r.get("is_hidden_topic_marker")]
    hidden = [r for r in store["rows"] if r["status"] == "hidden"]
    markers = fm.hidden_topic_markers(store)
    fm.save_memories(store, OUT / "store_before.json")
    (OUT / "people_before.json").write_text(
        json.dumps(people, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    (OUT / "README.md").write_text(
        "# Migration fixtures (Stage 4 S1)\n\n"
        "A snapshot of a realistic store, taken BEFORE a migration\n"
        "— built by `generate_fixtures.py` through the real paths\n"
        "(`learn_turn` / `correct`), never hand-written rows.\n\n"
        "## What is in the snapshot\n\n"
        "- **People book** (`people_before.json`): %d people — "
        "Nadia (neighbour), Tomas (uncle), Iris (cousin), Bell "
        "(librarian), Sana (friend).\n"
        "- **Live facts** (%d rows): goats, rye bread, bicycles, "
        "plum jam, cello, old maps, tomatoes, green tea, and the "
        "change of mind below (\"don't like oat cakes anymore\").\n"
        "- **A superseded value**: \"I like oat cakes.\" "
        "(2025-03-01) corrected to \"I don't like oat cakes "
        "anymore.\" (2026-06-01) — the old row stays with a "
        "valid_to window.\n"
        "- **A forgotten topic**: \"Sana keeps bees.\" taught then "
        "forgotten — %d hidden row(s) + %d hidden-topic marker(s). "
        "Both must survive a migration, and the fact must stay "
        "hidden after it.\n\n"
        "## What the harness asserts\n\n"
        "`tools/golden_suite.py: run_migration_fixture` loads these\n"
        "files, runs them through each migration (JSON -> SQLite,\n"
        "backup -> restore, JSON round-trip) and asserts zero lost\n"
        "facts: the same rows, the same content hash, and\n"
        "`verify()` reporting no lost rows. A planted loss — a row\n"
        "dropped from the migrated store — must fail the check.\n"
        % (len(people.get("people") or {}), len(live_facts),
           len(hidden), len(markers)))
    print("rows: %d (live %d, hidden %d, markers %d); people: %d"
          % (len(store["rows"]), len(live), len(hidden), len(markers),
             len(people.get("people") or {})))
    print("verify:", fm.verify(store))


if __name__ == "__main__":
    main()
