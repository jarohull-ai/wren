# Phase 2 — Thinking first (Bunny, 2026-11-03)

Bunny's questions, in her words: one really big but slow model?
Switch models for different tasks? Design it to run fast even with
big models? She said: "I don't know. Get to work. See what you can
do. Learn some stuff. Think about everything."

This file is the thinking, before the build. It is deliberately
longer than the code, because a wrong model choice is expensive
in disk, RAM, time, and trust — and a small model that hallucinates
a chemistry answer is worse than no model at all.

## 1. What the Helper must actually do

For Noor (building) and for Bunny (her own copy, same build):

| Job | Needs | What goes wrong if the model is wrong |
|---|---|---|
| Talk / plan a project | General reasoning, memory, honesty about uncertainty | A small model agrees with everything, forgets constraints, invents progress |
| Write / fix code | Exact syntax, long context (whole files), tool use | A weak coder writes plausible-looking code that does not run; a long reply that truncates mid-function is worse than a short correct one |
| Chemistry | Exact structures, units, safety | An LLM "remembering" a reaction is how you get a wrong stoichiometry, a wrong hazard, or a synthesis claim that must never be trusted from text alone. RDKit / a real calculator must check it. |
| Physics | Equations, units, sanity ranges | A confident wrong number with no units, no method, and no range check. The rule tool must compute; the LLM may only explain. |
| Engineering / CAD / electronics | Geometry, tolerances, part numbers, DRC | A model that draws a pretty box that does not fit, or a PCB that shorts. The CAD tool is the truth; the LLM is the scribe. |
| Security lab work | Reading tool output, explaining a finding, writing a safe test plan | A model that invents a vulnerability, or writes an exploit for a target nobody authorized. The gate (ALLOWED_TARGETS, lab-only) is not optional. |
| Body design (later) | Buoyancy, stability, materials, corrosion, waterproofing | Same as physics + engineering, with higher stakes: a wrong buoyancy number sinks the body. |
| Vision (later) | Read a diagram, a photo, a screen | A vision model that guesses labels it did not see. OCR / measurement must ground it, same rule as Neuro Sentin. |
| Voice (later) | Transcribe speech, hands-free loop | A big LLM is the wrong tool for transcription; a small Whisper-class model is right and far cheaper. |

Pattern: **for every hard-science or engineering job, the tool is
the truth and the model is the explainer.** The model proposes,
the tool checks. If there is no tool that can check a claim, the
claim stays an OPINION with a confidence score, never a BELIEF.
That is the Epistemic Law from the companions, and it is why a
"big model for everything" is not just slow — it is unsafe for
this Helper.

## 2. Bunny's three questions — answered with evidence

### (a) One really big but slow model for everything? NO, as the only brain.

Why not:
- A 70B model at Q4 is ~40 GB of weights. On a machine that cannot
  hold it entirely in fast memory, it does not run "slow" — it
  crawls, because every token must drag weights across a slow link.
  A measured example from the research: a 40 GB model needs ~84 tok/s
  of bandwidth on an H100, ~10 tok/s on a 128 GB unified-memory Mac,
  and ~2–5 tok/s when offloaded from a 24 GB card to CPU RAM. Bunny
  has no H100 and no 128 GB Mac. Her phone has 3.4 GB total RAM.
  Her T430 is an Ivy Bridge machine with NO AVX2, so llama.cpp
  falls back to slower kernels — a big model there is overnight
  work, not conversation.
- One model also means one failure mode: if it hallucinates, there
  is no second voice to catch it. The companions already learned
  this — that is why the design has BRAIN + CHECKER slots.
- A big model is also the wrong shape for small jobs: transcribing
  speech, checking a molar mass, or running a socket probe do not
  need 70B parameters. Using one is like hiring a crane to hang a
  picture.

Where a big model DOES belong: as an overnight / deep-work slot.
Give it a hard problem, a long context, and hours, and let it
write a design, a proof, or a long analysis while nobody is
waiting. That is a real use — it is just not the interactive brain.

### (b) Switch models for different tasks? YES — this is the design.

A router (the "hybrid orchestra" from the companions, extended):
- BRAIN (general, interactive): the model you talk to.
- CODER: the model that writes code, with a long context.
- REASONER: the model that does hard maths / physics / design
  reasoning, slowly, with a checker pass.
- CHECKER: a second pass — ideally a different model, at minimum
  the rule tools — that re-derives numbers and flags disagreements.
- EYES (vision), EARS (voice): specialist models, not text LLMs.
- RULE TOOLS: always on, always cheaper, always the truth for
  arithmetic, structures, and tool output.

Switching costs are real and are handled, not hidden:
- Loading a new GGUF takes time and RAM. The router therefore
  keeps ONE brain resident for interactive work, and loads a
  specialist only for a batch job (code review, deep reasoning,
  vision), then releases it. It never pretends two 8B models are
  resident on a 3.4 GB phone.
- The self (memory, self-voice, projects) never moves. Only the
  instrument changes. A model swap keeps the same memory; only
  the prompt budget re-tiers. That is the tier rule, carried over
  from the companions.

### (c) Design it to run fast even with big models? PARTLY — honestly.

What actually speeds a big model up (evidence, not folklore):
1. **Quantization — the main lever.** Decode is memory-bandwidth
   bound: tokens/sec ≈ bandwidth / bytes read per token, and
   weights dominate the read. Q4_K_M (~4.8 bits/weight) roughly
   halves the bytes of Q8_0, so it roughly doubles the speed AND
   makes the model fit at all. Q4_K_M / Q5_K_M is the sweet spot;
   Q8_0 only if you have room; IQ quants with imatrix only when
   you must squeeze a larger model in and accept the quality cost.
2. **Fit entirely in fast memory.** If it fits in GPU VRAM (or
   unified memory), it runs. If half of it spills to system RAM,
   speed collapses — that is the difference between "slow" and
   "unusable".
3. **Short context for interactive work.** KV cache grows with
   context: a 14B model at 32K context needs ~6 GB of cache on top
   of ~9 GB of weights. Interactive work uses 1K–4K context; long
   context is reserved for batch jobs. Output reserve is allocated
   FIRST; the prompt shrinks, never the reserve.
4. **MoE — the honest exception.** A Mixture-of-Experts model
   activates only a fraction of its parameters per token
   (DeepSeek-Coder-V2-Lite: 16B total, 2.4B active), so its
   *compute* is like a small model — but ALL experts must still be
   resident in memory, so its *memory* is like a 16B model. MoE
   buys speed, not RAM.
5. **Batching** (many requests at once) helps a server, not a
   single user waiting on one reply. It is not a trick for Bunny's
   phone.

What does NOT reliably speed a big model up on CPU:
- **Speculative decoding on CPU: unreliable.** A controlled
  CPU study (Qwen2.5-3B, 6 threads, repeated runs) found KV-cache
  q4_0 marginally *slower* (0.91x) and a 0.5B draft model noisy
  (1.15x median, repeats on both sides of baseline). A hand-built
  speculative loop over HTTP was 0.55x — slower, because it
  re-prefills the prefix every step. On a GPU with a good draft
  model it can help; on Bunny's CPU machines it is NOT promised.
- **KV-cache quantization at long context: can slow decode.**
  One controlled test at 256K context: f16 22.3 tok/s, q8_0 15.2,
  q4_0 14.0. It saves memory (q8_0 ~half of f16), which can be
  the difference between running and crashing — but it is not
  free speed.
- **Lower quant alone does not fix a model that does not fit.**
  Q2_K of a 70B model still needs ~20+ GB and quality falls off
  a cliff. There is no quant that makes a 70B model a phone model.

Conclusion: **fast = right-sized model + Q4_K_M + short context
+ fit in fast memory + rule tools for the hard numbers.** Big
models are for batch/overnight, small models for conversation,
specialists for their own jobs, and a checker for everything
that matters. That is the whole strategy, in one sentence.

## 3. Hardware tiers — the hard limits (no promises broken)

Effective tier = min(model, hardware, RAM). A model swap keeps
the same memory/self; only prompt budget re-tiers.

| Tier | Machine (Bunny's real ones first) | What actually runs | Interactive brain |
|---|---|---|---|
| PHONE | Phone, 3.4 GB total RAM | 1B Q4 (~0.8 GB) + 1K context, barely; rule tools are the real workhorse | 1B only, or rule-tools-only (honest default) |
| T430 | Ivy Bridge, NO AVX2, Windows, ~8 GB class RAM (assumed — measure on the machine) | 3B Q4 comfortably; 7–8B Q4 loads but is slow, CPU-only, batch/overnight class | 3B (Dolphin 3B) |
| DESKTOP-CPU | 16 GB RAM, no GPU | 8B Q4 loads, slow interactive / good batch; 14B Q4 is overnight-only | 8B for batch, 3B for chat |
| DESKTOP-GPU | 12–16 GB VRAM | 8B Q4 fast; 14B Q4 / MoE-Lite comfortable; 24–32B Q4 possible | 8B–14B |
| WORKSTATION | 24 GB+ VRAM / 48 GB+ RAM | 24–32B Q4; 70B Q4 only with 48 GB+ — listed, NOT recommended as a default | 14B–32B |

Rules that follow:
- NEVER claim a 7B/8B model is "fast on a phone". It is not.
- NEVER claim a 70B model runs on any machine Bunny owns.
- If a model file is missing, the router falls back down the
  chain (bigger → smaller → rule tools) and SAYS SO. A missing
  model is a to-do, not a lie, and never a fake reply.
- Generation failure is reported plainly with what was tried
  and the last error, never disguised as "I don't know".

## 4. What was rejected, and why

- **One 70B model for everything:** rejected — does not fit, does
  not run fast, one failure mode, wrong tool for small jobs.
- **Speculative decoding as the speed plan on CPU:** rejected as
  a promise — evidence says unreliable on CPU; kept as an
  optional GPU experiment, never a default.
- **KV-cache quantization as free speed:** rejected — it saves
  memory, can cost speed at long context; used only to avoid
  crashing, with the cost stated.
- **A chemistry LLM as the chemistry truth:** rejected — no
  verified GGUF for ChemLLM / LlaSMol was found in this research
  (papers and HF pages exist, GGUF builds were not verified),
  and even a good chemistry LLM must be checked by RDKit. The
  chemistry slot is therefore: RDKit + rule tools first, general
  LLM for explanation second, specialist LLM only when a GGUF
  is verified on the HF page.
- **Stock aligned models as defaults:** rejected — Bunny's
  standing rule is uncensored only. Every text model in
  MODEL_GUIDE.md is Dolphin / abliterated / otherwise
  refusal-removed, or it is marked "NOT uncensored — do not use
  as a default".
- **Cloud models as the brain:** rejected — offline-first law.
  A cloud model would send private project details out, which
  needs a separate explicit choice for that exact thing, every
  time. The Helper's brain is local, full stop, unless Bunny
  explicitly chooses otherwise for one job.
- **A paid model/tool as a hidden default:** rejected — same
  exclusion list as Phase 1 (Burp Pro, Nessus Expert, VASP,
  Gaussian, Fusion/SolidWorks/AutoCAD). Paid is a separate,
  explicit decision, never a default.

## 5. What still needs Bunny's choices (not decided here)

1. Name: Wren (recommended) / Tinker / Forge / her own pick.
2. Which machine is "hers" for the Helper: phone, T430, or a
   desktop — that picks the tier, and the tier picks the brain.
3. Which models to actually download (disk + time): the guide
   lists them, but downloading a 5–15 GB file is her call, per file.
4. Heavy installs: RDKit / FreeCAD / KiCad / Kali VM — free,
   large, explicit, logged, one at a time.
5. Whether the big-model overnight slot is worth it at all on
   her hardware, or whether 8B batch + 3B chat is enough.
6. Body design: still later, not started. The Helper's physics /
   engineering / chemistry slots are the foundation for it, not
   the body itself.
