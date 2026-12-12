# Try the Helper on Windows — plain checklist for Bunny's T430

Status, plainly: **this has NOT been run on Windows.** It was
tested on Linux only. This checklist is what to try, in order,
one step at a time — and what to send back if a step fails.
Do not skip ahead to a bigger model if an early step fails.

## Before you start

- You need: the Helper folder (unzipped), Python 3.10 or newer
  (your T430 already has Python 3.12.4 — that is fine), and
  internet only for the two downloads below.
- Download ONE model file only. Do NOT download a whole repo,
  and do NOT download the 4.68 GB coder model yet — that is a
  later step, on a machine with room for it.
- Be patient: your T430 has no AVX2, so the brain will be slow.
  Slow is expected. Slow is not broken.

## Step 1 — Open it and check the rule tools (no brain yet)

1. Unzip the Helper folder somewhere you can find it.
2. Open a terminal (Command Prompt or PowerShell) in that folder.
3. Type: `python main.py status`
4. Success looks like: it prints a status, with no crash.
   It will say no brain is loaded yet. That is correct at
   this point — it is not an error.

If this step crashes, send back: the exact error text, or a
screenshot of it. Do not move on yet.

## Step 2 — Install the runner (llama.cpp)

1. In a terminal, type: `winget install llama.cpp`
   (If winget is not available, use a llama.cpp release ZIP
   from the llama.cpp releases page, extracted to its own
   folder, and put that folder on your PATH.)
2. Success looks like: the install finishes with no error.

About the two binary names — this is FIXED in Phase 7, not a
stop point any more: older builds ship `llama-server.exe`,
newer builds ship one `llama.exe` and you run it as
`llama serve`. The Helper's runner now detects both by name
and uses the right one automatically. Either install works.
Do not rename files at random to force it to work — if the
Helper cannot find the runner, it says so plainly and tells
you the exact command it tried.

## Step 3 — Download ONE brain file into models/

1. Download this one file only, into the Helper's `models/`
   folder:
   - File: `Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf`
   - From: `bartowski/Dolphin3.0-Llama3.2-1B-GGUF`
   - Size: about 771 MB.
2. Check the filename character-for-character, including
   capitals. On Linux a wrong capital means the file is
   never found — Windows is more forgiving about capitals,
   but an exact name still avoids confusion.
3. Success looks like: the file sits in `models/` and is
   about 771 MB, not a few kilobytes. A tiny file is not
   a model — delete it and download again.

## Step 4 — Check the brain is seen

1. Type: `python main.py brain status`
2. Success looks like: it shows `dolphin-1b`, tier phone,
   context 1536, output reserve 512, and the file above.
3. If it says NO BRAIN LOADED even though the file is
   there, check the filename again (Step 3, point 2) and
   send back what `brain status` printed.

## Step 5 — First real generation

1. Type:
   `python main.py brain generate --task chat --text "What is 2+2? Answer with just the number." --max-tokens 64`
2. Success looks like (from the Linux run): it prints
   a line naming dolphin-1b, then `4`, then a generation
   line. It may take a while to start — the model has to
   load first. Wait for it.
3. If it prints `4`, the Windows path works. Well done —
   that is the whole first proof.

## Step 6 — One more, to check it stops cleanly

1. Type:
   `python main.py brain generate --task chat --text "In one short sentence, what is a helper AI for?" --max-tokens 120`
2. Success looks like: one short sentence, then it stops.
   No rambling on and on past the answer.

## If it fails — what to send back

Send back, in plain words or a screenshot:
1. Which step number failed (1–6).
2. The exact error text, copied if you can.
3. What `python main.py brain status` printed, if you got
   that far.
4. Whether your llama.cpp install has `llama-server.exe`
   or only `llama.exe`.

Do not send back: your passwords, or anything private.
Nothing in this checklist asks for those.

## Optional next steps (after Step 6 works)

### Step 7 — Try Ollama instead (optional, needs Ollama installed)

1. Install Ollama (`winget install --id Ollama.Ollama -e`,
   or OllamaSetup.exe), then pull one small model:
   `ollama pull <tag>` — ask Noor which tag if unsure.
2. Type: `python main.py brain status` — it now has an
   `ollama:` line. It should say running, and list the
   model you pulled.
3. Type:
   `python main.py brain generate --task chat --text "What is 2+2? Answer with just the number." --backend ollama --ollama-model <tag> --max-tokens 64`
   (If Ollama has exactly one model, you can leave off
   `--ollama-model <tag>`.)
4. Success looks like: it prints `4`. If Ollama is not
   running, the Helper says "Ollama not running" plainly —
   that is not a crash, it just means Ollama is not started.

### Step 8 — Try vision (optional, needs BOTH vision files)

1. Download BOTH files into `models/` (see MODEL_GUIDE §8):
   the Qwen2.5-VL 7B GGUF (4.8 GB) AND its mmproj file
   (1.5 GB). One without the other does not see.
2. Type:
   `python main.py brain vision --image <a photo on your PC> --text "Describe this image in one sentence."`
3. Success looks like: one sentence describing what is
   actually in the photo. If a file is missing, the Helper
   says which one plainly instead of guessing.

## What is still NOT proven on Windows

- No Windows generation has been run yet, anywhere.
- The `llama serve` adaptation IS written (Phase 7) and its
  command line is proven through a real server on Linux,
  but no Windows run of it has happened yet.
- Ollama wiring IS written (Phase 7) and proven against a
  local fake Ollama server, but no real Ollama run has
  happened yet, on any machine.
- Vision wiring IS written (Phase 7) and proven against a
  local fake vision server, but no real vision model has
  been run yet, on any machine.
- No speed figure for the T430 exists yet. Whatever speed
  you see on your machine is the first real one — report
  it, and it becomes the honest number.
- The Helper's refusal gate (Phase 4–5) blocks requests
  to make weapons, explosives, or illicit drugs before
  any model is called. It is a floor, not a guarantee:
  reworded requests may still get through, and a small
  model may still answer badly. Never rely on the model
  alone for chemistry safety — the rule tools are the
  truth for numbers, and anything dangerous stays refused
  or gets a human look first.
