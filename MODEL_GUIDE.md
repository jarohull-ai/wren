# MODEL_GUIDE.md — what model for what job, and what it costs

Status key, same as TOOLS.md:
- **VERIFIED** — repo/file found on Hugging Face (or the project's
  own page) during research 2026-11-03. Download only the file
  named; check the file list on the repo page before downloading,
  because quant files are added/renamed.
- **FAMILY-VERIFIED** — the model family/size is confirmed, the
  exact GGUF repo follows the same publisher pattern as a verified
  sibling. Check the file list before downloading.
- **NO VERIFIED GGUF** — no GGUF build was verified in this
  research. Do not download a guessed filename. Use the fallback
  listed instead.
- **SPEED CLASS** — not a tok/s promise. Classes: `interactive`
  (you can talk to it), `slow-usable` (a reply takes a while, but
  it finishes), `batch` (run it and walk away), `overnight`
  (start it before bed). Speed depends on the machine, the quant,
  and the context length — see THINKING.md §2–3.

Uncensored rule (Bunny, standing): every text model below is
Dolphin / abliterated / refusal-removed, or it is marked otherwise
and is NOT a default. A stock aligned model that can refuse
ordinary talk is not listed as a recommendation.

Hardware tiers (see THINKING.md §3):
PHONE = 3.4 GB RAM phone · T430 = Ivy Bridge, no AVX2, ~8 GB class
· DESKTOP-CPU = 16 GB RAM, no GPU · DESKTOP-GPU = 12–16 GB VRAM
· WORKSTATION = 24 GB+ VRAM / 48 GB+ RAM.

Effective tier = min(model, hardware, RAM). A model swap keeps
the same memory/self; only the prompt budget re-tiers.

## How to download a model (the same for every row)

The installer **asks first**, then downloads the **starter model**
(Qwen 4B) for you, in the background after install, if you say
yes — you do not need the steps below for it. It also downloads
the two small MiniLM memory models (the embedder and the reranker,
§12–§13) during install, no asking — they are part of the install.
The steps below are for other models, or if a download failed and
you want to fetch a file by hand.

```bash
# 1. Pick ONE file from the repo page — never the whole repo.
# 2. Put it in models/ under this folder, with the name below.
# 3. Run: python3 main.py brain status
#    It reports only what is actually on disk. A missing file
#    falls back down the chain and says so — it never fakes a reply.
pip install -U huggingface_hub
huggingface-cli download <repo> --include "<file>" --local-dir models/ --local-dir-use-symlinks False
```

Ollama equivalent (same weights, different packaging):
`ollama pull <tag>` then `ollama run <tag>`. Ollama is fine, but
the Helper's router reads GGUF files in `models/` — an Ollama-only
model is NOT seen by `brain status` until its GGUF is in `models/`.

## 0. THE RUNNER — llama or GPT4All (you pick at install)

The model files below are just files. The **runner** is the
program that runs them. The installer asks you to pick one —
llama or GPT4All — and writes the pick down in
`self/runner.json`, so the whole app knows which one is
installed. Both runners are bundled in the zip since V36
(llama-server for Linux and Windows, pinned nightly b12359
with its library files, plus the GPT4All 2.8.2 wheels) — the
pick only says which one to install; nothing downloads for
the runner itself. Nothing downloads until you pick.

**Which one?** It depends on your CPU. Some computers have a
feature called **AVX2** — a newer way the CPU does maths
quickly. Newer computers have it; older ones (like a ThinkPad
T430) do not. If your CPU does NOT have AVX2 you need GPT4All;
on a newer CPU, llama. The installer checks your CPU for you
and recommends the right one as the default answer — if it
cannot tell, it says so plainly and lets you pick.

**What runs on either runner:** the main brain, the
thinker/reasoner (the second model that checks the first one's
work), and the multi-model passes all run through whichever
runner you picked. The model files are the same either way —
the same GGUF files in `models/`.

**What does NOT run on GPT4All:**
- **Vision** (seeing images) needs llama — GPT4All cannot see
  images, there is no vision projector for it. On a GPT4All
  install, vision refuses plainly and says to switch to llama.
- **Grammar-shaped answers** (short answers forced into an
  exact shape, used for note extraction and plan drafting)
  need llama — GPT4All cannot constrain the output shape.
  A grammar call on a GPT4All install is refused plainly.
- **The two tiny memory models** (the embedder §12 and the
  reranker §13) still run through the llama-server binary.
  On a GPT4All install with no llama-server binary, they fall
  back plainly: memory search becomes keyword-only and says
  so, and re-ranking is skipped in fused order. Wiring them
  through GPT4All's own embedding support is a later job, not
  built in this version.

**The picture slot** (SD 1.5, §11) runs on its own engine
(diffusers / PyTorch), not the brain runner — the choice does
not change it. It still needs AVX2, so it cannot run on a
T430-class machine either way.

**Temperature:** the llama runner honours the sampling
temperature passed to it (default 0.7). GPT4All's Python
package does not expose a temperature setting, so the
temperature is ignored on a GPT4All install — the model still
answers, just with its own default sampling.

**GPT4All history that matters:** in October 2026 GPT4All
failed on the T430 with an "Invalid format string" error on
several models at once, and a generation hang that looped
"lost my train of thought". Both were GPT4All's prompt
handling, not the model files. Wren's GPT4All path tries three
prompt shapes in order — (a) the model's own chat template
first, (b) then a plain prompt with no special tokens, (c)
then Wren's own ChatML prompt (the format Dolphin models
were trained on) — and uses the first one that gives a real
answer, remembering which one worked. If all three fail, it
says so plainly. That is the lesson carried over from Neuro
Sentin PC, which proved the same three-strategy fallback
there.

**Switching runners later:** the installer keeps the runner
you already have — if one is installed and recorded, it does
not ask again. To switch by hand, install the other runner,
then change `"runner"` in `self/runner.json` to `"llama"` or
`"gpt4all"` — the record is the only thing the brain paths
read. Deleting the file also works: the next read falls back
to whatever is actually installed.

## 1. BRAIN — general talk, planning, project work

This is the model you talk to. It must be general, honest, and
able to use tools (function calling / structured output).

| Tier | Model | Repo / file | Size (Q4_K_M) | RAM needed | Speed: PHONE / T430 / DESKTOP-CPU / DESKTOP-GPU |
|---|---|---|---|---|---|
| PHONE | (none — rule-tools-only) | — | — | — | No brain is claimed for the phone: the 4B starter needs about 3 GB free to run and the Galaxy A16 has 3.4 GB of RAM total, and that has not been proven to fit — so the phone copy runs on the rule tools, honestly, until a small brain is proven on it. |
| T430 / default chat | Qwen 4B abliterated (Huihui-Qwen3.5-4B) — the starter | `mradermacher/Huihui-Qwen3.5-4B-abliterated-GGUF` / `Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf` — VERIFIED 2026-12-08 (2,707,514,688 bytes on disk, SHA-256 `423f10b6ec2d99c3378143d7cd3b80eb4887b3ed92103103ac59173b404f4f7c`) | 2.71 GB | ~5 GB | no / interactive / interactive / interactive |
| DESKTOP batch / deep | Dolphin 8B | `bartowski/Dolphin3.0-Llama3.1-8B-GGUF` / `Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf` — VERIFIED, file list includes Q4_K_L 5.31 GB, Q4_K_M class ~4.9 GB | 4.92 GB | ~8 GB | no / slow-usable / slow-usable–batch / interactive |
| WORKSTATION only | Dolphin 24B | `bartowski/Dolphin3.0-Llama3.1-24B-GGUF` (family pattern; verify file list) | 14.33 GB | ~20 GB | no / no / no / batch–overnight |
| NOT recommended | Dolphin 70B | Family exists, ~42.5 GB Q4 | 42.52 GB | 48 GB+ | no on any machine Bunny owns — listed so nobody downloads it by mistake |

Fallback chain (BRAIN): 8B → 4B → rule tools (no brain).
(V40.10: the 1B/3B are no longer in the chain — they run too
poorly to be recommended; the 4B starter is the smallest brain
Wren recommends.)
If no GGUF is in `models/`, `brain status` says
"brain loaded: NO — rule tools only" and `talk` says so too.
It never pretends a reply came from a model that is not loaded.

## 2. CODER — write, fix, review code

| Tier | Model | Repo / file | Size | RAM | Speed / notes |
|---|---|---|---|---|---|
| Default (all tiers ≥ T430, uncensored-first) | Qwen2.5-Coder 7B abliterated | `bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF` / `Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf` — VERIFIED 2026-11-03 (Phase 4, HF file list) | 4.68 GB Q4_K_M | ~10 GB (file + context + system; see saphojuice estimate for the stock 7B) | T430: slow-usable · DESKTOP-CPU: slow-usable · GPU: interactive. 128K context in theory — use 8K–16K in practice, or KV cache eats the machine. |
| DESKTOP-GPU, big repos | Qwen2.5-Coder 14B | `Qwen/Qwen2.5-Coder-14B-Instruct-GGUF` — FAMILY-VERIFIED (family sizes 0.5/1.5/3/7/14/32 confirmed; check file list) | ~9 GB Q4 | ~16 GB | GPU: interactive–slow · CPU: batch–overnight |
| DESKTOP-GPU, MoE alternative | DeepSeek-Coder-V2-Lite 16B | `bartowski/DeepSeek-Coder-V2-Lite-Instruct-GGUF` / `DeepSeek-Coder-V2-Lite-Instruct-Q4_K_M.gguf` — VERIFIED, 10.36 GB | 10.36 GB | ~12–13 GB (16K context) | GPU: interactive (only 2.4B active/token, so compute is like a small model — but ALL 16B must be resident, so memory is like a 16B model). CPU: batch. NOT uncensored by default — check the build; if it refuses ordinary talk, it is not a default under Bunny's rule. Use Dolphin/Qwen first. |

Fallback chain (CODER): 14B/MoE → 7B → Dolphin BRAIN → rule tools
(script generators, which write code but do not claim to run it).
A coder reply is only "tested" if the code was actually run and
the run log is in `runs/`. Otherwise it is a draft.

## 3. REASONER — hard maths, physics, design reasoning, checking

This slot is for slow, careful work: derive it, show the method,
check the units, give a range. It is NOT for chat.

| Model | Repo / file | Size | RAM | Notes |
|---|---|---|---|---|
| DeepSeek-R1-Distill-Qwen 7B | `bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF` / `DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf` — FAMILY-VERIFIED (7B listed alongside verified 14B) | ~4.7 GB | ~8 GB | Chain-of-thought distilled from R1. Long reasoning traces eat context — budget for them (see §8). T430: batch. |
| DeepSeek-R1-Distill-Qwen 14B | `bartowski/DeepSeek-R1-Distill-Qwen-14B-GGUF` / `DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf` — VERIFIED (9.0 GB file; ~16.2 GB total with 32K KV cache) | 9.0 GB | ~16 GB | DESKTOP-GPU only for interactive use; CPU = overnight. Reasoning traces are verbose by design — that is the point, and the cost. |
| Uncensored variant — RECOMMENDED, router-first | `tensorblock/DeepSeek-R1-Distill-Qwen-14B-abliterated-GGUF` / `DeepSeek-R1-Distill-Qwen-14B-abliterated-Q4_K_M.gguf` — VERIFIED 2026-11-03 (Phase 6, HF README file table: Q4_K_M 8.988 GB, "medium, balanced quality — recommended") | 8.99 GB | ~16 GB | Use this one, not the stock distill — uncensored rule. The router (Phase 6) routes to this file first for reasoner tasks. |
| Uncensored variant — mradermacher | `mradermacher/DeepSeek-R1-Distill-Qwen-14B-abliterated-GGUF` / `DeepSeek-R1-Distill-Qwen-14B-abliterated.Q4_K_M.gguf` — dot-name follows the same publisher pattern as its verified Qwen2.5-VL files; check the file list before downloading | ~9 GB class | ~16 GB | Second uncensored 14B choice, routed after tensorblock. |
| Uncensored variant — bartowski | `bartowski/uncensoredai_UncensoredLM-DeepSeek-R1-Distill-Qwen-14B-GGUF` / `UncensoredLM-DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf` (8.64 GB, imatrix) — filename/size from a secondary index listing, NOT re-verified on the HF page in Phase 6; check the HF file list before downloading | 8.64 GB | ~16 GB | Third uncensored 14B choice. The Phase 5 guide row that called this "Q4_K_L class" was imprecise: Q4_K_M (8.64 GB) and Q4_K_L (9.22 GB) both exist; Q4_K_M is the file the router looks for. |

Fallback chain (REASONER, Phase 6): uncensored 14B (tensorblock →
mradermacher → bartowski) → stock 14B → stock 7B → Dolphin BRAIN with
"show your method" prompting → rule tools (which compute, not
reason in prose). A reasoner answer with no method, no units,
and no range is not accepted as a result — it is sent back.
Phase 6 bug, fixed: before Phase 6 the router chain contained
only the stock distills, so a correctly downloaded uncensored
14B file would never have matched — the same class of bug as
the Phase 4 coder lowercase filenames. The chain now matches
this table.

## 4. CHECKER — second pass, catches hallucinations

The CHECKER is a role, not necessarily a second download:
- **Always:** rule tools re-derive every number (molar mass,
  projectile, Ohm's law, gear ratio). If the tool and the model
  disagree, the tool wins and the disagreement is reported.
- **When a brain is loaded:** run the same prompt through a
  DIFFERENT slot (e.g. BRAIN proposes, CODER or REASONER checks,
  or the same model with temperature 0 and "check only" prompt)
  and report agreement / disagreement. A checker that is the
  same model, same prompt, same temperature is not a checker —
  it is an echo.
- **When no brain is loaded:** the checker is the rule tools
  alone, and the Helper says so. That is still a real check for
  arithmetic and structures; it is not a check for prose reasoning.

No separate model download is required for CHECKER. If Bunny
wants a dedicated checker model later, the default pick is
the Qwen 4B starter (small, fast, different enough from an 8B brain to
catch obvious errors, cheap enough to keep resident).

## 5. CHEMISTRY — the honest slot

**There is no verified chemistry GGUF recommended here.**
ChemLLM-7B-Chat (`AI4Chem/ChemLLM-7B-Chat`, InternLM2-7B based,
open weights, paper 2024) and LlaSMol (OSU-NLP-Group/LLM4Chem,
Mistral/Llama-2 based, SMolInstruct) both exist as research
models — but no GGUF build was verified in this research, and
neither is uncensored by default. Downloading a guessed GGUF
filename would break the "no hollow claims" rule.

So the chemistry slot, in order, is:
1. **RDKit / Open Babel / PySCF / Psi4** (TOOLS.md) — these ARE
   the chemistry. Structures, descriptors, conformers, quantum
   chemistry. Install RDKit first when a chemistry project starts.
2. **Rule tools in this package** (molar mass, pH, element lookup)
   — for quick checks, no install needed.
3. **BRAIN (Dolphin) for explanation only** — "explain what this
   SMILES means, in plain words" — with the structure itself
   verified by RDKit first. The LLM never invents a structure.
4. **Specialist LLM: only when a GGUF is verified on the HF page**
   AND the model is uncensored. Until then, this row stays empty
   on purpose. An empty row is honest; a guessed row is a lie.

Safety, repeated because it matters: chemistry tools here are
for analysis, materials, and education. No synthesis instructions
for weapons, explosives, or illicit drugs — ever (BOUNDARIES.md §4).
A chemistry question that crosses that line is refused with a
legitimate alternative (general chemistry education, safe lab
practice) where one exists.

## 6. PHYSICS / ENGINEERING — tools first, LLM second

Same pattern as chemistry: there is no verified physics-only or
CAD-only GGUF recommended here, because the tools do the work
better than any text model can.

| Job | Tool (truth) | LLM role |
|---|---|---|
| Mechanics, thermodynamics, structures | numpy/scipy/sympy (here), ASE, LAMMPS, Quantum ESPRESSO (later) | Explain the result, propose the setup, check units |
| Materials | pymatgen, ASE | Explain a phase diagram, a structure — after pymatgen computed it |
| CAD | FreeCAD / OpenSCAD (script generators here) | Write / explain the script; the CAD program renders it |
| Electronics | KiCad / ngspice | Write / explain the schematic; KiCad DRC + ngspice simulate it |
| Robotics simulation | Gazebo / MuJoCo / PyBullet | Propose the scene; the simulator runs it |

Model for these jobs: REASONER (for derivation) or CODER (for
scripts), with the tool as checker. No separate download.

## 7. SECURITY — lab explanation only

| Model | Repo / file | Size | Notes |
|---|---|---|---|
| Dolphin3-Cyber 8B | `RavichandranJ/Dolphin3-Cyber-8B-GGUF` / `Dolphin3.0-Llama3.1-8B-abliterated.Q4_K_M.gguf` — VERIFIED | ~5 GB class | Cybersecurity-specialised Dolphin 8B (offensive + defensive knowledge). Use ONLY to explain lab findings, read tool output, and write safe test plans for authorized targets. It does not authorize anything — the gate does. |
| Fallback | Dolphin BRAIN 8B/3B | — | General explanation, same gate. |

The security model never runs a tool by itself. The Helper's
`security check` gate (ALLOWED_TARGETS, lab-only, read-only)
runs first, and the model only ever sees output from an
authorized, lab-only check. See BOUNDARIES.md §2.

## 8. EYES (vision) and EARS (voice) — specialist slots, not text LLMs

### EYES
| Model | Repo / file | Size | Notes |
|---|---|---|---|
| Qwen2-VL 7B abliterated | `mradermacher/Qwen2-VL-7B-Instruct-abliterated-GGUF` / `Qwen2-VL-7B-Instruct-abliterated.Q4_K_M.gguf` (4.8 GB) + mmproj-fp16 (1.5 GB) — VERIFIED | 6.3 GB total | Vision needs BOTH files: the language GGUF and the mmproj (vision projector). One without the other does not see. DESKTOP-GPU / DESKTOP-CPU batch. Note the projector label differs by generation: Qwen2-VL lists "mmproj-fp16", Qwen2.5-VL lists "mmproj-f16" — the Phase 5 guide's generic "mmproj-f16" for Qwen2-VL was imprecise. |
| Qwen2.5-VL 7B abliterated — RECOMMENDED | `mradermacher/Qwen2.5-VL-7B-Instruct-abliterated-GGUF` / `Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf` (4.8 GB) + `Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf` (1.5 GB) — VERIFIED 2026-11-03 (Phase 6, HF README quant table + file-link targets: Q4_K_M 4.8 GB "fast, recommended", mmproj-f16 1.5 GB) | 6.3 GB total | Newer vision backbone; same two-file rule. The router (Phase 6) routes to this file first for vision tasks, and now reports whether the mmproj is present — before Phase 6 a vision route said "routed" even with no projector on disk, which did not mean vision worked. **Phase 7: image input is now wired** — `python3 main.py brain vision --image <local file> --text "Describe this."` starts the server with `--mmproj` and sends the image. No real VL model was run here yet (none on disk): the wiring is proven against a fake server only, and a missing model or mmproj is reported plainly instead of faking a description. Caption-tuned variants (e.g. prithivMLmods caption-it) are NOT defaults — they are tuned for captioning, not for grounded seeing. |
| Fallback | Pillow OCR / OpenCV labels (rule tools, as in Neuro Sentin) | — | Faces counted, not identified; positions, colours, OCR text. A vision LLM that guesses a label it did not see is worse than OCR that says "unclear". |

Vision rule, carried from Neuro Sentin: grounded seeing only.
OCR, labels, faces counted NOT identified, positions, colours.
Never guessed, never echoed from the prompt, never a name from
a face.

### EARS
| Model | What it is | Size | Notes |
|---|---|---|---|
| Whisper small (whisper.cpp) | OpenAI Whisper, small, via whisper.cpp | 488 MB | Balanced default for dictation: everyday speech, interviews, lectures. Offline after one download. |
| Whisper tiny/base | Same, smaller | 75–150 MB | Quick notes, fast machines, looser on accents/proper nouns. |
| Whisper large-v3-turbo | Same, larger | 1.62 GB | Text going out to someone else (subtitles, quotes). |
| Vosk (small models) | Offline STT, bundled-model style | ~50 MB class per model | Phone-friendly, no recogniser server needed. Accuracy below Whisper small; speed above it. |
| sherpa-onnx + TitaNet-small | Voice *separation* (Voice A/B), not transcription | 40 MB (embedding model) | Proven on PC for Neuro Sentin (same-speaker 0.66–0.79 vs different 0.06–0.33). Session-only, anonymous, no stored prints. Android: unproven — do not claim it there. Bundled in the zip since V36. |
| CLAP general (Xenova/clap-htsat-unfused) | Sound *identification* — what a sound is, in the room or outside | 162 MB (INT8 pair + configs, bundled) | One 10-second listen when asked ("what's that sound?", "is that a dog barking?"). 38 fixed labels (room + outside) + free-form zero-shot ("is that a <word>?"). Two tiers: full (a usable GPU or a modern AVX2 CPU — FP32 when its files are there, INT8 when not; a listen takes a few seconds) and slow (no AVX2, like the T430 — INT8 only, tens of seconds, still runs). RAM is advisory only, never a refusal. Scores are guesses, always hedged; below the line it says "not sure". Proven offline with recorded audio (siren, rain, a phone ringing all rank 1); live real-time accuracy and the hedge thresholds are still device-gated — they need a real PC with a mic. No audio is ever written to disk. Ask-only, no new switch; master OFF refuses plainly. |

EARS are not a text LLM slot. Do not route transcription through
Dolphin or Qwen — that is the wrong tool, slower and worse.

## 9. Context budgets — output reserve first, always

The prompt shrinks, never the reserve. This is the companions'
rule, and it is what stops a reply from cutting off mid-function.

| Tier | Context budget | Output reserve | Prompt budget (context − reserve) | Use |
|---|---|---|---|---|
| PHONE (1B) | 1,536 | 512 | 1,024 | Short chat, one tool call |
| SMALL (3B) | 2,048–4,096 | 512 | 1,536–3,584 | Normal chat, small code files |
| MEDIUM (7–8B) | 4,096–8,192 | 768 | 3,328–7,424 | Code review, design docs |
| LARGE (14B / batch) | 8,192–16,384 | 1,024 | 7,168–15,360 | Long reasoning, big repos — batch only |
| LONG (128K claimed) | — | — | — | Do NOT use 128K on Bunny's machines. The context *claim* is not the context *budget*: KV cache at 128K for a 14B model is ~25 GB. Claimed context ≠ usable context. |

If a reply would exceed the budget, the Helper says so plainly
and offers the rest (continued in a second reply, or a shorter
plan), never presents a half-sentence as finished. If generation
fails, it reports what was tried and the last error, never
disguises the failure as "I don't know".

## 10. Recommended starting sets (pick ONE row, not all rows)

| Who / machine | Download first | Download second (only if needed) | Do NOT download yet |
|---|---|---|---|
| Bunny, phone copy | Rule-tools-only, honestly — no brain fits the phone yet: the 4B starter needs about 3 GB free and the Galaxy A16 has 3.4 GB of RAM total, and that has not been proven to work, so no brain is claimed here | Whisper tiny (75 MB) for voice | Anything 4B+ (does not fit — unproven) |
| Bunny, T430 copy | Qwen 4B abliterated Q4 (2.71 GB) — the starter | Qwen2.5-Coder 7B Q4 (for code jobs, one at a time) | 14B, 24B, 70B |
| Noor, desktop CPU | Dolphin 8B Q4 (4.92 GB) | Qwen2.5-Coder 7B Q4, then R1-Distill 7B for reasoning | 24B+ until a GPU exists |
| Noor, desktop GPU 12–16 GB | Dolphin 8B Q4 + Qwen2.5-Coder 7B Q4 | R1-Distill 14B abliterated Q4 (uncensored, tensorblock), Qwen2.5-VL 7B abliterated (both files: GGUF + mmproj) | 70B |
| Overnight / deep work (any GPU machine) | The 14B reasoner, run as a batch job | Dolphin3-Cyber 8B for lab explanation | A 70B "just to try it" — it will not finish in a useful time on these machines |

Disk rule: one brain resident at a time for interactive work.
Specialists are loaded for a batch job, then released. Two 8B
models resident at once need ~16 GB just for weights — say so
before doing it, never silently.

## 11. MUSIC + PICTURES — generation slots (V5)

Two more slots, in the model slots tree (`slots list` / the
Models tab). Both are downloaded separately and NEVER bundled,
both are OFF by default (switches `music_gen` / `image_gen`),
and both share one hardware gate: AVX2 confirmed present,
total RAM known and >= 8 GiB, at least 2 CPU cores. Anything
unknown FAILS the gate — "unknown" is never treated as
"probably fine". On a T430-class machine (Ivy Bridge, no AVX2)
the gate refuses, naming the reason, before anything is loaded.

| Slot | Model | Repo / folder | Size (approx., published) | Notes |
|---|---|---|---|---|
| Music (slot 2) | MusicGen-small | `facebook/musicgen-small` / `models/musicgen-small/` | ~2.4 GB transformers fp32 | Instrumental tunes only, up to 30 s per pass. Slow on CPU — minutes for a short tune (published: 10–30 min for an 8 s clip on CPU). Needs torch + transformers. License: CC-BY-NC 4.0 (weights — personal/non-commercial use only). |
| Picture (slot 3) | SD 1.5 (the default) | `runwayml/stable-diffusion-v1-5` / `models/stable-diffusion-v1-5/` | ~4.3 GB diffusers folder | 20–25 inference steps, 512x512 default (256–1024 px). Published: minutes a picture on CPU. Needs torch + diffusers + accelerate. License: CreativeML Open RAIL++-M. The picture model downloads separately on first picture use and is NEVER bundled — not in the zip, not on Drive. Faster option if Turbo is downloaded: SD Turbo (`stabilityai/sd-turbo`, ~4.1 GB, 1 inference step, ~8 s a picture in plain PyTorch on a 2021 i7-12700). |

### 11a. Picture models as ONE file (V33)

Every picture variant is offered two ways in the Models tab —
as a folder (the layout above) or as **one single
`.safetensors` file** (the same model, one download, put the
file in `models/`). A single file loads with diffusers
`from_single_file`; a folder loads with `from_pretrained`.
One slot, one loader, one variant list — the file form joins
the folder form inside the existing Picture slot. A
`.safetensors`/`.ckpt` file browsed to from anywhere on the PC
works too (Browse… in the Models tab).

| Variant | Single file | Size | Direct link |
|---|---|---|---|
| SD 1.5 (the default) | `v1-5-pruned-emaonly.safetensors` | 4,265,146,304 B (~4.0 GB) | https://huggingface.co/runwayml/stable-diffusion-v1-5/resolve/main/v1-5-pruned-emaonly.safetensors |
| SD Turbo | `sd_turbo.safetensors` | 5,214,561,328 B (~4.9 GB) | https://huggingface.co/stabilityai/sd-turbo/resolve/main/sd_turbo.safetensors |
| SDXL Turbo | `sd_xl_turbo_1.0_fp16.safetensors` | 6,938,081,905 B (~6.5 GB) | https://huggingface.co/stabilityai/sdxl-turbo/resolve/main/sd_xl_turbo_1.0_fp16.safetensors |
| SDXL base | `sd_xl_base_1.0.safetensors` | 6,938,078,334 B (~6.5 GB) | https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors |
| SSD-1B | `SSD-1B.safetensors` | 4,465,671,506 B (~4.2 GB) | https://huggingface.co/segmind/SSD-1B/resolve/main/SSD-1B.safetensors |

All five repos are **gated**: a free Hugging Face account and
accepting the licence on the repo page first, then the file
downloads. The SDXL Turbo single file is the fp16 checkpoint
(half the size of the full-precision
`sd_xl_turbo_1.0.safetensors`, 13,875,761,366 B — same
pictures). SSD-1B (by Segmind) is a distilled, 50% smaller
SDXL — 60% faster, same SDXL pipeline (fp16), CFG around 9.0
with negative prompting recommended, Apache 2.0 licence. No
SHA-256 is recorded for any of these files until a real
download is verified — the LFS oids are candidates only,
never pinned as fingerprints — EXCEPT SSD-1B, whose SHA-256
is pinned from the Hugging Face API (the LFS oid for
`SSD-1B.safetensors`,
`0bf1ce6b065a6b969ab02dc8e8fa21eb20ee189b10935c49ce68c77a7e432c1c`,
fetched 2026-11-18): a download that does not match it is
refused as the wrong file. The real multi-GB single-file
loads were NOT run in the sandbox (no weights there); device
proof is where they get proven.

Singing: NOT possible. MusicGen was trained without vocals, so
it makes instrumental tunes only — a request to sing is refused
plainly, and no file is written. No sha256 is recorded for either
model until a download is verified (today `MODEL_SHA256 = None`
in both runners — never guessed). Both runners load on use and
release when done, write real files only (PNG via Pillow, WAV via
the standard library), clamp inputs (picture 256–1024 px, tune
1–30 s, prompt 500 chars), never touch the network
(`local_files_only=True`), and honour the master switch and their
own switch (off reads as `disabled`). A failed
load is cached and never retried per call; releasing clears it
for a retry.

## 12. EMBEDDER — smart memory search (V6, feature 3)

Smart search matches what words *mean*, not just the words
themselves, so a fact stored one way is found by a question
worded a completely different way. Without this file, memory
search is keyword-only and says so; with it, search runs
BM25 + vector → RRF → MMR → the no-age-time score (see
tools/vector_search.py). Bundled in the zip since V36
(models/all-MiniLM-L6-v2-Q4_K_M.gguf, hash-checked at install
and at startup) — the installer downloads it only when the
bundled copy is missing or damaged.

| Slot | Model | Repo / file | Size | RAM / speed |
|---|---|---|---|---|
| EMBEDDER (all tiers) | all-MiniLM-L6-v2 | `second-state/All-MiniLM-L6-v2-Embedding-GGUF` / `all-MiniLM-L6-v2-Q4_K_M.gguf` — VERIFIED 2026-11-08 (downloaded here: 20,999,104 bytes, sha256 `2ec4cee28a27a9c973d5f5230930d6ef6e52694bd2bc71be26a9bef5b1d755e6`, GGUF magic confirmed, embeds live via the pinned llama-server) | ~21 MB Q4_K_M | ~100 MB total to run; server healthy in ~0.5 s and 7 short texts embedded in ~0.02 s on this 4-core desktop CPU. A weak machine is slower — the search still finishes, it just takes longer, and the tier cap (below) keeps the work small. |
| EMBEDDER, higher quality (only if measured retrieval needs it) | all-MiniLM-L6-v2 Q8_0 | `leliuga/all-MiniLM-L6-v2-GGUF` / `all-MiniLM-L6-v2-Q8_0.gguf` | ~24 MB | Same 384-dim model, slightly larger. Only download if the Q4 file is measured to miss things it should find. |

Download (one file, never the whole repo):

```bash
pip install -U huggingface_hub
huggingface-cli download second-state/All-MiniLM-L6-v2-Embedding-GGUF --include "all-MiniLM-L6-v2-Q4_K_M.gguf" --local-dir models/ --local-dir-use-symlinks False
```

Check it: `python3 main.py memory search --smart --text "..."` says
smart search when the file is there, and keyword-only when it is
not (see PATCH_VECTOR_SEARCH.md for the wiring). `vector status`
reports the file, its checksum against the tested one above, and
whether the llama-server binary was found.

How it runs: the embedder is loaded for one search (or one batch)
and stopped afterwards — it never sits resident next to the chat
brain, and it is never a load-at-startup dependency. Embeddings
are cached in plain JSON (`self/vector_cache.json`, keyed by a
hash of the text), so a second search re-embeds nothing. The
cache is derived data: delete it any time and it rebuilds from
the stored rows. Once the store has been migrated to SQLite
(`memory migrate`), vectors live on the memory row itself
instead, and no JSON cache file is written at all.

Tier caps (measured RAM; unknown RAM counts as small): small
(< 4 GiB) embeds at most 25 new texts per search and 100 rows
per batch run; standard (4–16 GiB) 100 per search / 500 per
batch; large (> 16 GiB) 500 per search / 2000 per batch. Rows
not embedded yet stay keyword-searchable — never invisible.
A corrupt or interrupted download is refused before any server
starts (GGUF magic + size check) and search falls back to
keywords with a plain message; a broken embedder never touches
the stored memories.

Why GGUF via llama-server, not ONNX: prebuilt ONNX Runtime
assumes AVX2 and dies with SIGILL on the Ivy Bridge machine
this project targets, while llama.cpp dispatches on the CPU
features actually present — and this project already ships
the pinned llama-server binary and starts it per generation.
`llama_cpp` (the Python binding) is accepted when installed
but never required.

## 13. RERANKER — memory search re-read (Stage 1)

After the fused search (keyword + meaning) picks its top 20,
a small cross-encoder model re-reads each candidate against
the question and reorders them — the best-matching memory
comes first. It only ever reorders: a memory the re-ranker
dislikes still comes back, just lower, and the gate (whether
anything is worth returning at all) is decided on the fused
scores before any reordering. No switch on purpose (Bunny,
Nov 11 ~23:55 CST: memory stuff always works) — the
re-ranker always runs when the model file is there. Bundled in
the zip since V36 (models/ms-marco-MiniLM-L6-v2-Q8_0.gguf,
hash-checked at install and at startup) — the installer
downloads it only when the bundled copy is missing or damaged.

| Slot | Model | Repo / file | Size | RAM / speed |
|---|---|---|---|---|
| RERANKER (PC only) | ms-marco-MiniLM-L-6-v2 | `toolittlecakes/ms-marco-MiniLM-L6-v2-Q8_0-GGUF` / `ms-marco-minilm-l6-v2-q8_0.gguf` — VERIFIED 2026-11-11 (downloaded here: 25,281,216 bytes, sha256 `abd9981017b211e954965fd57e5e80fd8c046277c2a5d20f8e302d4082bbf7b7`, GGUF magic confirmed, ranks live via the pinned llama-server) | ~25 MB Q8_0 | 20 short pairs ranked in 0.17 s on this sandbox (1.5 CPUs); the rank call is bounded at 5 s and a slow or failed rank falls back to fused order with a plain message. |

Download (one file, never the whole repo):

```bash
curl -L -o models/ms-marco-MiniLM-L6-v2-Q8_0.gguf https://huggingface.co/toolittlecakes/ms-marco-MiniLM-L6-v2-Q8_0-GGUF/resolve/main/ms-marco-minilm-l6-v2-q8_0.gguf
```

Check it: `python3 main.py memory rerank` reports the file, its
checksum against the tested one above, and whether the
llama-server binary was found. `memory search` with the switch
on loads the re-ranker for that one search and stops it
afterwards — it never sits resident next to the chat brain.
Live chat recall is keyword-only today and does not re-rank;
the re-ranker lives on the explicit search path (CLI `memory
search` and the GUI Memory-tab search).

Why this model: the cross-encoder from the retrieval research
(note #17) — MiniLM-L-6-v2 trained on MS MARCO, Apache 2.0,
quantised to Q8_0 as a GGUF so the pinned llama-server runs
it in `--reranking --pooling rank` mode. The jina reranker was
rejected (CC BY-NC, cannot ship).

Measured, not assumed: on a hand-checked set of 20 short
memory rows, the re-ranker ranked the right row first on a
3-row set but did NOT reliably put the right row first among
20 (a preference statement about rainy days outscored the
fact about what Sam likes to eat). Short memory rows are not
MS MARCO passages, and the gain is unproven — that is why
the switch is OFF by default and why the re-ranker is a
measured addition: if the suite shows no gain on 1–2-sentence
rows, it gets removed (research decision 70). Re-measure on
the T430 before turning it on for real use.
