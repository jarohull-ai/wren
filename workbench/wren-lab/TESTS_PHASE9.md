# TESTS — Phase 9 (2026-11-08, Linux sandbox, no brain loaded)

Phase 9 adds the soak-and-digest loop to Wren, Bunny's order
2026-11-07 ~19:54 CST: "add that to the build for all 3"
(Android, PC, and Wren). This is Wren's version, adapted to what
Wren is — a downtime CLI with NO screen access. Learning-by-
watching (visual) was ordered for PC + Android-if-feasible, NOT
for Wren, and this phase does not add it: Wren cannot see a
screen, and says so plainly instead of faking it.

## 0. What the loop is (design)

Soak → full → digest → again, while the switch is on:

1. SOAK. Owner turns soak into a short-term buffer
   (`runs/soak-state.json`) as they happen in `talk`, and files
   the owner explicitly asked Wren to watch (`soak watch <path>`)
   soak in as change events when their mtime/size moves. Nothing
   is watched that Wren was not asked to watch. Guest turns never
   soak. Refused turns never soak (the refusal gate runs first).
2. FULL. The buffer is full at 20 items or 8000 characters of
   soaked text, whichever comes first. Small on purpose — the
   digest is meant to run often, in small bites.
3. DIGEST. The importance judge runs over the buffer (the same
   judge the live talk path uses). What scores goes into forever
   memory. Turns the live path stored nothing from get a second
   chance *in context*: a topic repeated across the buffer counts
   (two turns sharing 2+ content words store). Watched-file
   changes become episodic rows ("Watched file <path> changed on
   <date>"), with a short excerpt in the digest report, not in
   memory. The contradiction scan runs as a safety net.
   Curiosities are noticed from the open loops, same shape as the
   end-of-day review. One summary row covers the rest of the
   batch. Then the buffer clears and the digest report is written
   to `runs/digest-<date>-<seq>.json`.
4. AGAIN. Soaking resumes immediately — the next turn lands in
   a fresh buffer.

The loop's own switch is `soak_digest` in `self/switches.json`,
default OFF, with a plain-language explanation in the `soak`
command and in README.md. `soak digest` refuses when the switch
is off; `soak digest --force` digests once anyway (the owner
asked for this one digest). Master OFF or Private Mode stops the
loop entirely.

What the digest does NOT do: it never re-stores a turn the live
path already stored (no duplicate rows — the buffer entry records
`stored_live`); it never runs corrections again (the live path
already ran them); it never learns from helper turns or guest
turns; it never deletes anything (supersede/hide only, through
the existing forever_memory machinery).

Wren is a CLI, not a daemon: the loop advances when Wren is
invoked (talk / soak commands). There is no background process,
and the buffer waits patiently between invocations. The digest
is deterministic and bounded (at most 50 items per digest, file
reads capped at 4000 characters, excerpts capped at 500). No
model calls, no network. A digest never raises on a weird file —
an unreadable file is noted in the report, not a crash.

Shape of the pattern: this mirrors the Neuro Sentin
consolidation pass (scan, dedup, store, one reflection) from the
tiered-forever-memory design — but with Bunny's no-fade rule
instead of fading: nothing fades, the summary rolls the batch
up and the rows stay.

## 1. Setup fixes found while building (not the loop)

**Stale name loop.** The tree was freshly named Wren (SELF.md
"# Self — Wren", live row 14 "My name is Wren, chosen by Bunny
on 2026-11-07." — both confirmed before building), but
memories.json row 9 ("Open loop: Bunny picks a name.") was still
live. It is now superseded (reason "resolved", logged in the
corrections log), conservation holds (live 11, superseded 3,
total 14 before the loop work).

**Stale status line.** `main.py status` still printed "Helper
(name not yet chosen by Bunny)". It now prints "Wren — Helper"
and shows the soak_digest switch. Regression test added (CLI
status says Wren).

## 2. Full suite — 189 tests, 0 failures

Command: `python3 -m unittest discover -s tests`
(final run 2026-11-08, after the fixes below).
165 Phase 8 tests + 24 new soak tests (13 unit, 5 digest,
6 CLI integration on copied trees). Refusal gate still 30/30
(`test_gate_still_30_of_30`).

**One test bug found by the run, fixed in the test (not the
code).** `test_full_by_chars` appended the same long turn
twice — the buffer dedupes by turn hash, so the second append
was correctly refused and the buffer never filled. Fixed the
test to use two different long turns.

## 3. Live proof — soak → full → digest → resume (copied tree)

Method: clean copy of the tree (models/, bin/, runs/,
__pycache__ excluded — the Phase 8 method), NO brain loaded
(rule replies; the loop is deterministic and brain-independent,
and real generation through the talk path was proven in Phase 8).
Baseline before the proof: live 11, superseded 3, total 14,
conservation holds.

- `soak on`, `soak watch --path projects/notes.txt` ("Watching
  projects/notes.txt.").
- 20 owner turns: a worry ("I am really worried about the robot
  body leaking when it swims."), a like ("I love the new
  bridge."), a repeated-topic pair ("The old bridge was crowded
  on Saturday." / "...again today."), a question ("What time is
  it?"), a correction ("I don't like The Neon Owls anymore." —
  "Got it — noted. I didn't have the old one stored, so there
  was nothing to change."), plus 13 distinct short notes. The
  watched file was changed after turn 10.
- Turn 19 printed:
  `[soak: buffer was full (20 items) — digested 20 item(s): 0
  relearned, 2 repeated-topic, 1 watched-file change(s), 0
  contradiction(s). Buffer clear — soaking again.]`
- After: `memory verify` live 18, superseded 3, total 21,
  conservation holds. The 7 new rows: 3 from the live talk path
  (worry, like, dislike) + 2 repeated-topic rows + 1 watched-
  file episodic row + 1 summary row ("Soaked 19 turn(s) and 1
  watched-file change(s) on 2026-11-08, about: bridge, again,
  old, crowded, worried."). `memory search --text bridge` finds
  the like row, both repeated rows, and the summary row.
  `memory search --text "Watched file"` finds the episodic row
  and the summary row. Digest report: `runs/digest-2026-11-08-
  1.json`, entries_seen 20, buffer_remaining 0.
- Turn 20 ("The radio plays static.") landed in a fresh buffer:
  `soak status` shows ON, buffer 1/20 items, still watching
  projects/notes.txt. Soaking resumed.
- The real tree was never written by the proof: re-verified
  after, live 11, superseded 3, total 14, holds.

## 4. Honestly unproven / not built

- No Windows run; no real Ollama server/model run; no real
  vision-model run; no embedder (retrieval is keyword-only,
  diagnostics says so plainly); no live search wired.
- Learning-by-watching (visual) is NOT in Wren — that is PC +
  Android work, ordered for v8. Wren watches chat turns and
  named files only, and says so.
- The digest's file handling remembers that a watched file
  changed, not the file's whole contents — ask Wren to read a
  file if its contents matter.
- The loop advances only when Wren is invoked. There is no
  daemon, no scheduler, no background process — if nobody runs
  Wren, nothing soaks.
- Digest timing on weak hardware is unmeasured (deterministic
  stdlib work only — no model calls — but no timed run on a
  phone-class machine exists).
- The summary row's topic words are frequency-ranked content
  words, not a model-written summary. "again" can show up as a
  topic word; it marks repetition, which is meaningful here.
