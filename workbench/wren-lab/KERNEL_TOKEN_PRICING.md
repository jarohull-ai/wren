# Kernel token pricing — a standing rule (fixer #9)

Research note #34, fixer #9. Set 2026-11-11. There is no git
in this tree, so the rule lives here, in plain text, where the
next builder will see it — and in short form in
`SWITCHES_AND_FEATURES.md` ("Rules for future builds").

## The rule

Every future addition to the talk kernel (the persona prompt)
or to the capability summary the brain reads MUST be priced in
tokens against the PHONE budget FIRST, and the price written
down here, BEFORE the addition is built. No kernel or
capability-summary change lands without its price on the
record. The phone budget is the binding one: the smallest
brain is the one that breaks first, and it broke already
(defect D, 2026-11-11 — every 1B memory turn refused "Prompt
too long" because the kernel had grown past the 1024-token
budget, and nobody had priced it).

## How to price an addition

1. Build the kernel exactly as the talk path does
   (`main.py` cmd_talk / `gui/chat.py` chat_turn:
   `persona.build_prompt(tier=..., capabilities=...)`).
2. Count it TWO ways and write both down:
   - chars/4 (the rough estimate the trimmer uses), and
   - the real tokeniser (`tools/runner.py count_tokens_real`
     against a running llama-server's /tokenize endpoint —
     dense text counts ~43% more than chars/4, so the
     estimate alone is not a price).
3. Compare against the phone budget: context 1536, output
   reserve 512, prompt budget 1024 — and the trimmer aims at
   90% of it (fixer #3), so the working budget for the
   kernel + memory + request is **921 tokens**. The kernel
   is the first thing in the prompt and the last thing to
   trim, so every token it takes is a token memory cannot
   have.
4. If the addition pushes the kernel past the working
   budget, the addition does NOT go in as written: shorten
   it, make it conditional (compact form on the phone tier),
   or move it out of the kernel (a switch the brain reads
   on demand, not a line it carries every turn).

## Prices on the record (measured 2026-11-11)

| Piece | Chars | Tokens (chars/4) | Tokens (real tokeniser) |
|---|---|---|---|
| Whole kernel, phone tier, full capability summary | 2,126 | 531 | **488** |
| Whole kernel, phone tier, compact capability summary | 1,975 | 493 | **451** |
| Whole kernel, large tier, full capability summary | 2,126 | 531 | **488** (same text as phone) |
| Capability summary alone (full) | 1,504 | 376 | **339** |
| SYSTEM_PROMPT (the runner's wrapper, alone) | ~505 | 126 | **123** |
| Phone prompt budget (context 1536 − reserve 512) | — | 1024 | — |
| Phone working budget (90% trim margin, fixer #3) | — | 921 | — |

Real-tokeniser prices measured 2026-11-11 against the live
1B server's /tokenize endpoint. Note the direction: for
prose (the kernel) chars/4 OVERcounts (531 estimated, 488
real), while for dense text (URLs, code) it UNDERcounts by
~43% — that is why the rule demands both numbers. The
runner's overhead estimate (147 tokens for the wrapper) is
also conservative: the SYSTEM_PROMPT alone is 123 real
tokens, and the ChatML markers add only a few more, so the
trimmer over-budgets the wrapper and never under-budgets it
(defect D's gap is closed from both sides).

The capability summary is 376 of the kernel's 531 tokens —
more than two-thirds. That is where the next saving comes
from if the kernel ever needs to shrink: the summary, not the
persona lines.

## Log

- 2026-11-11: rule set; kernel priced at 531 tokens (chars/4)
  of the 1024-token phone budget (921 working). Real-tokeniser
  prices measured the same day on the live 1B server: kernel
  488 real tokens (compact 451), capability summary 339 real
  — the chars/4 estimate overcounts prose, so the kernel is
  cheaper than the estimate says, and the 921-token working
  budget leaves 433 tokens for memory + request after the
  kernel.

- 2026-11-12: Stage 5 S1 relationship prompt line priced —
  "Relationship: warm, 12 kind turns, 1 unkind, last unkind
  3 days ago" (67 chars, 16.75 chars/4): 21 real tokens
  alone, 22 marginal in the kernel (full and compact alike).
  Kernel with the line: 564 real full / 527 compact, working
  budget 921 — 394 tokens left for memory + request on the
  compact phone kernel. Kernel WITHOUT the line is 542 / 505
  real now (Nov 11: 488 / 451) — the growth since Nov 11 is
  the Stage 4 switch additions, not this line.
