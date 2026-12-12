# Phase 8 — Forever Memory (Worker A notes)

Built 2026-11-07. Plain files only, no SQLite, stdlib only, no
network, no model calls. Genderless language throughout code,
comments, tests, and strings. Every example in code and tests is
invented (Alex Rivera, Jordan Lee, Sam Okafor, The Neon Owls).

The one law: memories are NEVER hard-deleted. "Remove" means
SUPERSEDE or HIDE. There is no delete code path in
`tools/forever_memory.py` (the only occurrence of the word
"delete" is inside the reply string "not deleted"). Age alone
NEVER moves a row to cold.

## What was built

`tools/forever_memory.py` — one pure module:

1. **Tiered store** (`self/memories.json`). Exact contract row
   schema: `id, kind (episodic|semantic|procedural|emotional|
   associative), text, importance 0-100, confidence 0-100,
   frequency (distinct days accessed), status
   (live|superseded|merged|rolled_up|hidden), tier (warm|cold),
   created, valid_from, valid_to, superseded_by, merged_into,
   source, topic`. Additive extras, documented in the module
   docstring: `hidden_at, relation, identity_field, polarity,
   is_hidden_topic_marker, confirmations, merged_from,
   access_days`. Warm = live rows, indexed and searchable. Cold =
   superseded/merged/rolled_up rows in the same file, excluded
   from per-reply retrieval, searchable on demand and answerable
   to point-in-time questions with date labels.
2. **Conservation.** `verify()` returns live/superseded/merged/
   rolled_up/hidden/total/holds/lost. Equation holds after every
   operation in the tests.
3. **Corrections.** Parser (forget/hide first, then change
   markers, then wrongness markers) + applier + append-only log
   (`self/corrections.json`, entries: `raw_clause, action,
   target, reason, date`, plus `old_text, target_row_id,
   new_row_id`). Singleton rules enforced at insert in
   `store_row`: one live gender / sexuality / name row, one live
   relationship row per relation; dislike supersedes like AND
   like supersedes dislike, both directions. Never-do rules:
   bare pronouns match nothing; vague-only values match nothing;
   questions never correct; non-owner turns never correct;
   hypotheticals and third-person quotes never correct; partial
   names match only on the full value or a unique first name
   (otherwise the reply asks "which Jordan?"). Old row text is
   never rewritten. Hidden rows never leak into retrieval;
   un-hide restores to live and clears `hidden_at`, log keeps
   the history. Catalogue covered: A1–A4, B1/B1b/B2/B1c, C1–C3,
   D1, E1–E2, F1–F2, G1a–G1d, G2, H1–H5, I1–I2, J1–J2, K1, L1,
   M1, N1–N3, plus the downtime `contradiction_scan` (reason
   `contradiction`, older of a live pair superseded).
4. **Importance judge** (deterministic, no model):
   `judge_importance()` scores 55–95, never flat 50. Friend
   lens: a problem someone is having, something someone went
   through, what someone did with a friend; signals emphasis,
   repetition, worry, plans, goals, people loved. Never stores
   questions, vague targets, or guest turns. Owner-only, silent.
5. **Other-people memory** (`self/people.json`): one record per
   person keyed by told name only (never face/voice), with
   speaker-role tracking (`itself / owner / named other /
   unknown guest`), recall by told name (first-name-only only
   when unique), `forget_person()` hides the record, aliases
   kept on rename. Never mixed with the owner's memories.
6. **Retrieval.** Keyword leg (BM25-lite with light stemming,
   stdlib) + a clean vector-leg seam: an optional `embedder`
   callable, default `None` → keyword-only, and diagnostics says
   plainly "no embedder loaded — keyword-only retrieval; no
   model downloaded". No model is downloaded here; which model
   to download is Bunny's decision. Fusion RRF(k=60), MMR
   (λ=0.75) against near-duplicates, then query-time score
   0.45·relevance + 0.30·importance + 0.15·frequency +
   0.10·confidence with NO age term. Abstention gate (default
   0.40): best score below threshold → `[]`, never the least-bad
   match. Hidden/superseded rows never enter retrieval; cold
   rows only via `search_cold()`; `answer_point_in_time()`
   answers from cold with date labels and never answers hidden
   rows (hidden-topic line instead).
7. **Migration.** `migrate_from_memory_json()` imports
   `self/memory.json` (facts, opinions with their confidence,
   projects, open loops) as live semantic rows, importance
   50–70, confidence from the opinion where present else 70,
   source `"memory.json import"`. Idempotent via the
   `imported_from_memory_json` marker (second run imports 0).
   `self/memory.json` is left untouched and still readable.

## Files

- `tools/forever_memory.py` (new, ~1,900 lines)
- `tests/test_forever_memory.py` (new)
- `self/memories.json` (new — seeded by migration: 12 live rows)
- `self/corrections.json` (new — empty, `{"entries": []}`)
- `self/people.json` (new — empty, `{"people": {}}`)
- `WORKER_A_NOTES.md` (this file)

NOT touched, as ordered: `main.py`, `SELF.md`,
`BOUNDARIES.md`, `switches.json`, `memory.json`,
`tools/brain.py`, `tools/security.py`, `tools/runner.py`,
`tools/ollama.py`, and no other file in `tools/`.

## Tests

`python3 -m unittest discover -s tests -v` — **140 tests, 358
assertions, all passing** (0.05 s). Coverage: every correction
case in the catalogue as it applies to a CLI helper, singleton
rules both directions, conservation after every operation,
importance judge (never flat 50; questions/vague/guest never
stored), people records, retrieval scoring with the no-age-term
proof, abstention, cold search + point-in-time, migration
idempotency, save/reload round trip.

## Live proof (invented data, run 2026-11-07)

Seeded: girlfriend Jordan Lee (2021-06-01), like The Neon Owls,
favourite colour deep violet (importance 95, 2021), favourite
snack plain toast (importance 55, today).

- Supersede: "Alex Rivera is my girlfriend now" → reply "Got it
  — Alex Rivera is your girlfriend now. I've kept the old one
  tucked away, not deleted." Old row: status `superseded`,
  `valid_to 2023-02-01`, `superseded_by 5`. Verify:
  live 4, superseded 1, total 5, holds True.
- Hide: "forget that I like The Neon Owls" → row `hidden`,
  `hidden_at 2023-02-02`; `retrieve("The Neon Owls")` → `[]`.
  Verify: live 3, superseded 1, hidden 1, total 5, holds True.
- Retrieval, no age term: query "favourite" →
  deep violet (2021, importance 95) score 0.825 first,
  plain toast (today, importance 55) score 0.678 second.
  Unrelated query → `[]` (abstention).
- Cold search "Jordan Lee" → the superseded row, label
  `2021–2023`. Point-in-time "who was my girlfriend in 2022?"
  → "Back then you told me User's girlfriend is Jordan Lee
  (2021–2023)."
- People: `remember_person("Sam Okafor")` → lookup "Sam" finds
  it (mentions 1); `forget_person` → lookup returns `None`.
- Judge: worry text 83, plan text 63, question `None`, "I like
  stuff." `None`.
- Diagnostics: embedder "none — keyword-only retrieval; no
  model downloaded. Which model to download is Bunny's
  decision." Final verify: live 3, superseded 1, hidden 1,
  total 5, holds True.

## Honestly unproven items

- **No live run against `main.py`.** The module is not wired
  in yet (by design — the coordinator integrates). Nothing
  here has been exercised through the real CLI `talk` path.
- **No real embedder.** The vector leg is a seam only; only a
  fake embedder was used in tests. Real semantic retrieval
  (paraphrase matching) is unproven until Bunny picks a model
  and it is loaded. Keyword-only retrieval is the honest
  current behaviour and is what diagnostics reports.
- **Correction parser is phrase-table based**, per the design
  (same discipline as the other extractors). Unusual phrasings
  outside the tables fall through to normal learning instead
  of correcting — silent non-correction, not a wrong
  correction. The downtime `contradiction_scan` is the safety
  net for those.
- **Values extracted by the correction parser keep the case
  of the turn as typed** ("Alex Rivera" stays "Alex Rivera").
  Matching is case-insensitive throughout.
- **Frequency** counts distinct days via `record_access()`;
  the wiring below must call it for rows actually used, or
  frequency stays 0 (retrieval itself does not mutate the
  store, by design).
- **Downtime tidy-up beyond the contradiction scan** (dedup
  merge pass, daily summaries, profile promotion, weekly
  entity rebuild) is NOT built — only `rollup_rows()` and
  `contradiction_scan()` exist as the deterministic pieces.
  No daily/weekly job is scheduled.
- **Point-in-time answers** match on year ranges from
  `valid_from`/`valid_to`; a cold row whose validity window
  was never closed (no `valid_to`) matches every later year,
  which is correct for "used to" rows but broad for open
  ranges.

## Wiring calls for main.py integration (coordinator does this)

All in `tools/forever_memory.py`. Default paths resolve to
`self/` next to the module; every function also accepts an
explicit path. Suggested integration points (do not wire in
this phase):

```python
from tools import forever_memory as fm

store = fm.load_memories()            # dict; {} if missing
log = fm.load_corrections()
people = fm.load_people()

# 1. Store / learn a turn (owner turns only; call AFTER the
#    question filter and AFTER correct() — corrections first,
#    then the remainder goes through learning):
fm.learn_turn(store, text, speaker="owner", date="YYYY-MM-DD",
              source="owner turn", log=log)
# -> {"stored": row | None, "importance": int | None, "reason": str}
#    Returns stored=None for questions, guest turns, vague
#    targets, and turns not judged important.

# 2. Correct (parse + apply; call BEFORE learn_turn):
fm.correct(store, text, speaker="owner", date="YYYY-MM-DD",
           last_cited_ids=[...], log=log, people=people)
# -> {"applied": [...], "nothing_found": [...], "vague": bool,
#     "changed": bool, "needs_clarification": str | None,
#     "reply_text": str}
#    reply_text == "" means "not a correction turn — fall through
#    to normal learning". A non-empty reply_text is the fixed
#    confirmation to send (bypasses the brain, like the existing
#    remember-command confirmation). last_cited_ids is the
#    session-only list of memory ids cited in the previous reply
#    (for bare "that's wrong" — G1b); main.py must record it.
#    Memory-write gate: only call when memory writing is allowed
#    (switches / Private Mode off); if off, reply plainly that
#    memory writing is off and change nothing.

# 3. Retrieve (per reply, live warm rows only):
fm.retrieve(store, query, top_k=5, embedder=None,
            threshold=0.40)
# -> [{"row": row, "score": float, "relevance": float, "rrf": float}]
#    [] means abstain ("I don't know"). Pass an embedder callable
#    embedder(text) -> list[float] to enable the vector leg; with
#    None it is keyword-only and diagnostics says so.
#    After a row is actually used in a sent reply, call:
fm.record_access(store, row_id, date="YYYY-MM-DD")
#    (distinct days only; same-day repeats count once.)

# 4. Verify / diagnostics:
fm.verify(store)
# -> {"live","superseded","merged","rolled_up","hidden","total",
#     "holds": bool, "lost": int}
fm.diagnostics(store, embedder=None)
# -> counts, live_by_kind, hidden_topics, embedder status string,
#    conservation_holds. Use for a Memory tiers diagnostics view.

# 5. People lookup (other-people memory, told names only):
fm.remember_person(people, name, note="", speaker_role="owner",
                   date="YYYY-MM-DD")   # speaker_role: itself /
#    owner / named other / unknown guest
fm.lookup_person(people, name, include_hidden=False)
fm.forget_person(people, name)           # hides the record
fm.unhide_person(people, name)
fm.list_people(people, include_hidden=False)

# 6. On-demand cold access (never per reply):
fm.search_cold(store, query, include_hidden=False, top_k=10)
fm.answer_point_in_time(store, query)
# -> {"answer": str, "rows": [...], "year": int | None,
#     "hidden_topic": bool}

# 7. Downtime (once a day, idle, never during a chat):
fm.contradiction_scan(store, date="YYYY-MM-DD", log=log)
# -> {"contradictions_found": int, "notes": [...]}; surface the
#    notes as a system note, never as a chat question.
fm.rollup_rows(store, [row_ids], summary_text, date=..., log=log)

# 8. Migration (run once at first use; idempotent):
fm.migrate_from_memory_json(store)
# -> int rows imported (0 on second run). Leaves
#    self/memory.json untouched.

# 9. Persistence (atomic replace via a .tmp file):
fm.save_memories(store)
fm.save_corrections(log)
fm.save_people(people)
#    Save after learn/correct/people changes. The store is plain
#    JSON; the whole file is rewritten per save (same as the
#    existing memory.json behaviour — a SQLite live store is a
#    later decision, not this phase).
```

Notes for the integrator:

- `correct()` must run before `learn_turn()` on the same turn,
  and a turn that `correct()` handled (non-empty `reply_text`)
  must NOT also go through the brain as a question.
- `parse_correction()` / `apply_correction()` are the lower
  levels if the reply path needs them separately; `correct()`
  is the one-call form.
- `store_row()` is the insert path that enforces singletons
  and like↔dislike rules — new facts should go through it (or
  `learn_turn()`), never by appending to `store["rows"]`
  directly, or the singleton rules can be bypassed.
- Never write a delete path. Never set a row's `status` by
  hand outside this module's helpers. Never move a row to
  cold because of age.
