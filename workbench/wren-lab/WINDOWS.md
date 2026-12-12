# Windows path — Bunny's T430 (Windows 10, Ivy Bridge, NO AVX2)

Status, plainly: **NOT run on Windows.** No Windows run was done in this
sandbox (Linux only). These are researched steps to try on the T430,
with the parts that are unproven marked as such. Do not present this
as a tested Windows install.

## What the Helper needs on Windows

1. Python 3.10+ (T430 already has Python 3.12.4, which is fine).
2. This folder, unzipped somewhere you can find it.
3. A local runner (llama.cpp or Ollama) + one GGUF file in `models/`.
4. Then: `python main.py brain status` and
   `python main.py brain generate --task chat --text "Hello."`

## Option A — llama.cpp (preferred, matches the Linux runner)

The Linux Phase 3 runner starts a binary called `llama-server`.
On current Windows builds this has changed, and that matters:

- Older releases ship `llama-server.exe`. Newer releases consolidated
  into one `llama.exe` with subcommands: `llama serve` replaces
  `llama-server -m model.gguf`. **Phase 7: the adaptation is
  written** — `tools/runner.py` detects the binary by name and
  inserts the `serve` subcommand only for `llama[.exe]`. Its
  command line is proven end-to-end through a real server on
  Linux (see TESTS_PHASE7.md); a Windows run of it is still
  unproven until Bunny runs it on her T430.
- Easiest install route reported for Windows: `winget install llama.cpp`
  (officially supported package manager path; handles PATH).
  Alternative: a release ZIP from the llama.cpp releases page,
  extracted to its own folder.
- CPU-only is expected on the T430: no AVX2 means llama.cpp falls
  back to slower kernels. Expect the 1B model to be usable and slow,
  and the 3B model to be a patience test. An 8B model is not a
  realistic T430 target.
- Download ONE file only, into this folder's `models/`:
  `Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf` from
  `bartowski/Dolphin3.0-Llama3.2-1B-GGUF` (771 MB, verified in
  Phase 3). For the coder slot later:
  `Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf` from
  `bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF` (4.68 GB,
  verified 2026-11-03) — do NOT download the whole repo.

## Option B — Ollama (simpler install, different model store)

- Download `OllamaSetup.exe` from ollama.com/download (Windows 10
  22H2 or newer; no admin rights needed; it runs as a tray service
  on localhost:11434). Or: `winget install --id Ollama.Ollama -e`.
- Ollama then downloads and stores its own models (e.g. a small
  model pull). **Those Ollama models are NOT GGUF files in this
  folder's `models/`, so the Helper's router will NOT see them**
  — but **Phase 7 wired an Ollama HTTP path** (`tools/ollama.py`,
  `brain generate --backend ollama --ollama-model <tag>`), so an
  Ollama model can now be used as a brain by naming it. No real
  Ollama run has happened yet — the client is proven against a
  local fake Ollama server only (see TESTS_PHASE7.md).
- Do not run `ollama run` with a large model on the T430 expecting
  it to be fast: RAM, not the installer, is the limit.

## What to try first on the T430, in order

1. Unzip the Helper, open a terminal in that folder.
2. `python main.py status` — rule tools only, no brain yet. This
   should already work.
3. Install llama.cpp (Option A), download the 1B GGUF into `models/`.
4. `python main.py brain status` — it should now show dolphin-1b.
5. `python main.py brain generate --task chat --text "What is 2+2? Answer with just the number."`
   Expected (from the Linux run): `4`. Anything else is a result
   to report back, not a failure to hide.
6. If step 4 shows NO BRAIN LOADED despite the file being there,
   check the filename character-for-character (case matters) and
   the GGUF header — the Phase 4 coder filename bug was exactly
   this class of mistake.

## Unproven on Windows (do not claim otherwise)

- No llama.cpp Windows build was run here. No Ollama Windows
  install was run here. No GGUF was generated on a T430.
- The `llama serve` adaptation and the Ollama HTTP wiring are
  written (Phase 7) and proven against local fake servers / a
  shim on Linux; a real Windows run and any T430 speed figure
  are still future work, to be measured on the T430 itself.
- No vision model has been run anywhere yet; the vision wiring
  (Phase 7) is proven against a local fake vision server only.

## AMD graphics cards — ROCm is not supported (V33)

Wren's graphics-card runner is built for NVIDIA cards (CUDA)
and for Vulkan. AMD's ROCm path is NOT supported and nothing
here tries to use it: on a computer with only an AMD card and
no usable CUDA or Vulkan runner, Wren says so plainly and runs
the brain on the CPU instead — slower, but it still works, and
nothing is installed or faked to pretend otherwise. If you have
an AMD card, pick Vulkan when the installer offers it; if
Vulkan is not offered either, the CPU is the answer, and the
installer says so. (This is docs only: no ROCm support was
built.)
