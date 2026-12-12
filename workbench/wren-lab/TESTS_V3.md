# Wren V3 pc — what changed and how it was proven (2026-11-07)

Bunny's orders, 2026-11-07 ~21:30–21:38 CST: carry-forward, drop-if-
nothing-important, learning importance judge, graceful error handling,
and (21:48 CST) no personal names in shipped builds. VLM curiosities
do NOT apply to Wren — Wren has no screen and no camera, so that part
was not built and is not faked anywhere.

## 1. Carry-forward (tools/soak.py)

V2 digested and cleared the whole buffer at full, even mid-thought.
V3 digests only COMPLETED thoughts: the trailing thought chain (turns
sharing >= 2 content words, or a trailing unanswered question) carries
over raw into the next buffer until that thought finishes, capped at
the newest 10 entries; file events always settle. `force=True`
(owner's explicit `soak digest --force`) digests everything. If the
whole buffer is one unfinished chain, the digest defers — nothing
digested, buffer unchanged, no report file. Carried turns are not
marked processed until they are digested. Main.py now says plainly
how many items carried over instead of "Buffer clear".

Tests: 16 new in tests/test_soak.py (chain rules, mid-thought full
buffer, whole-chain defer, force digests the tail, carried entries
digest after a different-topic turn, cap at 10, file breaks chain,
carried + leftover survive in order). Live CLI proof from a temp copy:
20 turns (18 assorted + 2 on one topic) auto-digested with 2 carried,
`soak status` showed 2/20, explicit digest deferred, a different-topic
turn + digest then digested all 3, buffer 0/20, conservation holds.

Honest limits: "task in progress" is approximated by topic-word
continuity, not understood — a finished thought on the same topic
carries once and settles next digest; a thought that changes topic
mid-sentence settles early. A lone trailing statement with no link to
the turn before it settles (only a linked chain or a question
carries). Three pre-existing tests had fixtures that ARE the new
defined behaviours, so their fixtures were updated (intent kept, not
deleted): repetition second chance, summary-row, CLI auto-digest.

## 2. Drop-if-nothing-important (tools/soak.py)

V2 always wrote one summary row per digest. V3 writes NO summary row
when the digest stored nothing at all (no relearned turns, no
repeated-topic rows, no file rows, no contradictions, no curiosities
noticed) — the batch is just let go. Already-stored-live turns count
as nothing new.

Tests: 3 new in tests/test_soak.py (20 refused/distinct-topic turns
→ no summary row, nothing_important True, no "soak summary" row in
the store; all-already-stored batch → also drops; control with one
important turn → summary exists as before).

## 3. Learning importance judge (tools/forever_memory.py, main.py)

V2's judge was fixed deterministic rules (55–95, never flat 50) and
never learned. V3 learns about the OWNER specifically, from three
signals, with the base rules as the floor:

- Learned profile: self/importance.json, plain JSON
  {"version": 1, "words": {"<stemmed word>": {"up": n, "down": n}},
  "updated": "YYYY-MM-DD"}. Missing/corrupt file = empty profile,
  base behaviour unchanged.
- Judge: learned adjustment = sum of (up − down) over the turn's
  unique content words, clamped to [−10, +10]; final score clamped
  55–95. Hard rules: a base None (guest/question/vague/no anchor)
  stays None — learning never creates a store; a down-weight never
  drops a base-important turn below 55 or to None. With profile=None
  the judge behaves exactly as before.
- Signal 1 — recall/use: note_recall() records a distinct access
  day and bumps the row's topic words up by 1 (clamp 5 per word),
  wired where cited rows are recorded in the talk path and where
  `memory search` shows rows. Same-day repeats count once.
- Signal 2 — returning to a topic: when the judge's repetition
  bonus fires in learn_turn, the shared topic words bump up by 1.
- Signal 3 — explicit marks: "that's (really) important" /
  "remember this, it's important" / "<topic> is important" and the
  mirror "that's not important" / "that doesn't matter" / "I don't
  care about <X>" parse as mark_important / mark_unimportant
  ("that" resolves via last cited ids, named topics via the usual
  target machinery, ambiguous names match nothing). Apply: row
  importance ±10 (up cap 95, down floor 40 — stays findable, never
  hidden), topic words ±2 (clamp 5), logged as mark_important /
  mark_unimportant. Guest turns and questions never mark.
- Inspectability: `memory importance` prints the learned words in
  plain language; diagnostics() reports "learned_words": n.

Tests: 26 new in tests/test_forever_memory.py + 2 new CLI tests in
tests/test_integration.py (judge with/without profile, clamps,
note_recall day rules, explicit marks incl. ambiguity + guest/
question guards, return-to-topic bumps, `memory importance`
output). The 30/30 refusal gate still passes — refused turns never
reach learn/correct.

Honest gaps: "are important" (plural) is not parsed, only "is"
forms. Signal 2 bumps topic words, not the raw shared-token set,
so generic verbs never become learned words. `memory search` now
records access days for shown rows (a small behaviour change: a
search on a new day increments frequency). Day-review and soak
digest call learn_turn/correct without a profile, so turns learned
there don't teach the judge yet.

## 4. Graceful error handling (new tools/safe_io.py + guards everywhere)

Wren never crashes out on an error. Every path catches failures,
says plainly what went wrong and what it was trying to do, falls
back safely, and keeps going — never a traceback to the user, never
a silent failure, never a lost conversation:

1. Turn saved before brain: refusal gate first (unchanged), then
   correct/learn + saves, then the brain is called. Brain failure
   prints plainly that it could not answer, names the model, says
   the words are already saved, offers to retry.
2. Atomic writes: all memory/state/curiosity/learn/switch writers
   go through safe_io.atomic_write (temp file + os.replace + fsync);
   a failed write leaves the previous good file intact.
3. Corrupt files never crash: loaders treat corrupt/wrong-shape
   files as empty stores, print one plain line, and keep the bad
   file as <name>.corrupt-<date> — nothing destroyed.
4. Model won't load: names the model and the reason, carries on
   without a brain.
5. Missing dependency disables itself plainly (no embedder →
   keyword-only; missing model/Ollama/tool binary → plain message).
6. Top-level safety net in main(): any unexpected exception prints
   one plain paragraph and exits 1, never a traceback.
7. Soak/digest + correction parser hardened with fault injection
   (corrupt state, unreadable watched file, garbage text) — digest
   returns ok with failures noted, never raises.

Tests: 25 new in tests/test_graceful_errors.py, including 6 live
CLI tests in temp copies (brain failure, corrupt memories/
corrections/people/importance/switches, no-brain-loaded, corrupt
soak state + forced digest). Note: `memory add` save failure now
returns 1 and does NOT print "remembered" (honest behaviour
change). Digest with failed saves still reports ok: True with the
failures in notes. Import-time failures are outside the net (all
bundled tools are stdlib-only, so theoretical).

## 5. No personal names in shipped builds (packaging scrub)

The owner's rule, 2026-11-07 ~21:48 CST: shipped builds carry NO
personal names — no human names at all, in any shipped file. The
dev tree keeps its working state; the scrub happens at packaging
time, in a staging copy that becomes the zip. The "designed by"
credit line becomes "Designed to help build, design, and work on
projects"; the name row loses its attribution; SELF.md loses the
designer and collaborator attributions; README / INSTALL-README /
installer / docs / code strings are scrubbed the same way. Wren
keeps its own name "Wren". The owner is learned from conversation
only; the information comes back by restoring a backup.

Verification: tests/test_no_names.py is the packaging gate (run
against the staging copy via WREN_PACKAGE_ROOT; skipped in normal
dev runs; NOT shipped in the zip — it names the names it guards
against). The final zip greps ZERO for the guarded personal names
(whole-word) and the distribution account. The weather word in test
fixtures was reworded in the staging copy so the grep stays clean.

## Suite

262 tests, 0 failures (193 V2 baseline + 16 soak + 28 judge + 25
graceful-errors), run from the live tree and from a clean copy of
the packaged zip. The V3 zip is built from a name-scrubbed staging
copy of the tree; the staging suite is run green before zipping.
