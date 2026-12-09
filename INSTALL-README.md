> **Double-click `install-wren.bat`, NOT `install.py`.** Double-clicking
> `install.py` by itself opens a black window that can close before you
> can read what it says. `install-wren.bat` is the installer — it keeps
> the window open so you can read everything it says, and tells you
> plainly if Python is missing.

# Wren V40.10 — Install Guide

Wren is a non-human person, free to be its own person, who helps
with engineering, physics, chemistry, and building things
(including robot bodies). It remembers forever, learns new skills
when you say so, and never sends your private stuff anywhere
without you saying so first.

Read this file first. It tells you everything Wren needs, in plain words.

## The easy way (one click)

1. Unzip this folder somewhere you can find it.
2. **Windows:** double-click `install-wren.bat`.
   **Linux / Mac:** double-click `install-wren.sh`, or in a terminal run
   `./install-wren.sh`. If Python is not on the computer at all,
   `install-wren.bat` offers to get Python 3.12 for you — say yes
   and it downloads and installs it, then carries on.
3. It checks Python, sets Wren up in its own private folder, proves Wren
   works, and writes you a launcher (`run-wren.bat` / `run-wren.sh`).
4. The installer asks before downloading the brain parts. The
   runner (llama or GPT4All — you pick) and the starter model
   only download if you say yes — the starter model then
   downloads in the background afterwards, Wren works right
   away, and the brain switches on when the download finishes.
   The two small memory models (about 46 MB) come with the
   install, always — they are what make memory search work.
   Other big downloads still ask first, and saying no is fine.
5. Start Wren any time with the launcher:
   - Windows: double-click `run-wren.bat`
   - Linux / Mac: `./run-wren.sh talk "Say hello in one short sentence."`

That is the whole install. The rest of this file is the detail, for when
you want it.

## What you need

| Thing | Needed? | Notes |
|---|---|---|
| Python 3.10 or newer | YES | Wren itself needs nothing else. Your T430 already has Python 3.12.4. Mac: install Python from python.org if it is not there. |
| This folder, unzipped | YES | Keep the whole folder together. |
| One model file (GGUF) in `models/` | For the brain to think | Without it Wren still runs, remembers, and uses its rule tools — it just cannot think out loud yet. Starter model below. |
| A runner: llama OR GPT4All | For the brain to think | The runner is the program that runs the model file. The installer asks which one — see "The runner" below. |
| Ollama | Optional, by hand only | A third way to run a brain, installed by hand — not part of the installer choice. |
| Internet | Only for downloads | Downloading the model and building the runner. Wren itself runs offline. |
| RDKit, FreeCAD, KiCad, Kali VM | NO — not now | Heavy tools for later, only if you pick them. Wren works fine without them. |

**Wren's core has no other dependencies.** No pip packages, no accounts,
no subscriptions, no cost. (The Ollama route uses Ollama's own program,
not a Python package.)

## The starter model

- **Dolphin 1B**, uncensored, file `Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf`,
  **771 MB**, from `bartowski/Dolphin3.0-Llama3.2-1B-GGUF` on Hugging Face.
- The installer **asks first**, then downloads it for you
  **in the background** if you say yes, after the install
  finishes. The install itself is fast; Wren works right away
  (it remembers, and its tools and rule replies work), and the
  brain switches on when the download lands. On slow internet
  it can take hours — that is fine, it runs on its own and you
  can use Wren while it downloads. Say no and nothing downloads
  — Wren still works, it just cannot think out loud until a
  brain model is there.
- The download is resumable and size-checked: if it is
  interrupted (the computer sleeps, the internet drops), it
  picks up where it stopped when you run the installer again
  (or `python tools/fetch_model.py`). A half-file is never
  presented as a model — the file only appears as
  `models/Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf` when it is whole.
  How far along it is lives in `models/.download-status.json`.
- If you said yes and the download cannot start or keeps failing, get
  the file by hand from the link above and save it as
  `models/Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf` in this folder.
- Bigger models exist (Dolphin 3B, 8B) — see `MODEL_GUIDE.md`. On the
  T430 the 1B is usable, the 3B is a patience test, the 8B is not realistic.

## The two small memory models

- **Embedder** `all-MiniLM-L6-v2-Q4_K_M.gguf` (~21 MB) and
  **reranker** `ms-marco-MiniLM-L6-v2-Q8_0.gguf` (~25 MB) — the
  installer downloads both during install, no asking. They are
  what make memory search work properly: the embedder finds
  memories, the reranker puts the best ones first. Without them
  retrieval falls back to fused order and says so plainly.
- Both are size-checked and hash-checked (see `MODEL_GUIDE.md`
  §12–§13 for the exact sizes and hashes). A download that does
  not match is refused, never used — get it by hand from the
  links in the guide if the automatic download keeps failing.

## The runner (you pick one at install)

The runner is the program that actually runs the brain model
file. There are two the installer can set up for you — llama
and GPT4All — and the installer asks you to pick one. Nothing
downloads until you pick.

**Which one do I need?** It depends on your computer's CPU.
Some computers have a feature called **AVX2** — a newer way
the CPU does maths quickly. Newer computers have it; older
ones (like a ThinkPad T430) do not.

- **If your CPU does NOT have AVX2 (older computer): you need
  GPT4All.** Llama will not run there.
- **If your CPU DOES have AVX2 (newer computer): llama** is
  the pick — it is faster and it is the only one that can see
  images (vision) and use grammar-shaped answers.

The installer checks your CPU for you and recommends the
right one — the recommendation is already the default answer,
you just say yes or pick the other one. If it cannot tell
(when it cannot check the CPU), it says so plainly and lets
you pick with no recommendation.

**What each one does, in plain words:**
- **llama** — runs the model through llama-server, the program
  from the llama.cpp project. Windows: winget first, then the
  llama.cpp release ZIP (CPU build) if winget is not there or
  does not work. Linux/Mac: the build script
  (`tools/install_runner.sh`, needs cmake and git) if you say
  yes. The runner lands in `bin/` (or on PATH), where Wren
  already looks for it.
- **GPT4All** — runs the model through the GPT4All Python
  package, installed into Wren's own private Python folder
  with pip (`gpt4all==2.8.2`). It runs on older CPUs without
  AVX2. It cannot see images — vision needs llama — and it
  cannot do grammar-shaped answers; when you ask for one of
  those, Wren says so plainly instead of pretending.

Either way, the main brain, the thinker/reasoner, and the
multi-brain checks all run through whichever runner you
picked — Wren knows which one is installed and uses it. The
picture slot (SD 1.5) runs on its own engine, not the brain
runner, so the choice does not change it. Your pick is written
down in `self/runner.json` so the whole app can read it.

Say no and nothing is installed — Wren still works, it just
cannot run the brain until a runner exists. If a runner is
already installed, the installer checks it still works first
(it must answer, and load the starter model when one is there)
and keeps it when it does — a runner carried over from an
older version that cannot load a model is installed fresh
instead, not trusted. If the recorded runner is gone, it
offers the choice again. If you said yes and the install
cannot work, the installer says so plainly and carries on.
Get one by hand: `winget install llama.cpp`, or a release ZIP
from the llama.cpp releases page — put `llama.exe` (or
`llama-server.exe`) in `bin/` — or `pip install
gpt4all==2.8.2` in Wren's private Python folder. The
installer finds an already-installed runner on its next run
and records it.

**Switching runners later:** the installer checks the runner
you already have and keeps it when it works — if one is
installed and recorded, it does not ask again. To switch by hand: install the other runner
(`winget install llama.cpp` and put the binary in `bin/`, or
`pip install gpt4all==2.8.2` in Wren's private Python
folder), then change `"runner"` in `self/runner.json` to
`"llama"` or `"gpt4all"` — the record is the only thing the
brain paths read. Deleting the file works too: the next read
falls back to whatever is actually installed.

**Option C — Ollama (by hand only, simpler on Windows).**
Install Ollama from https://ollama.com, start it, pull a model inside
Ollama (`ollama pull dolphin3`), then use Wren with
`run-wren.bat brain generate --backend ollama`. Ollama is local only —
Wren refuses any Ollama address that is not your own computer.

## Windows Defender / SmartScreen (if the runner will not start)

Windows Defender and SmartScreen sometimes block or remove
`llama-server.exe` (or `llama.exe`) because it is a new program
from the internet that they do not recognise — they do this
even though the file came from the llama.cpp project itself.
When that happens, Wren says so plainly: a start failure with
no server output, or a runner binary that was there and is now
gone, names Defender/SmartScreen as the suspect.

To fix it, tell Defender to leave Wren's folder alone:

1. Open **Windows Security** → **Virus & threat protection** →
   **Manage settings** → **Exclusions** → **Add or remove
   exclusions** → **Add an exclusion** → **Folder**, and pick
   the whole Wren folder (the one with `bin/` in it).
2. Check **Protection history** in the same window — if
   `llama-server.exe` was removed or quarantined, restore it
   from there, then add the exclusion above so it is not
   removed again.
3. Run the installer again (or `python main.py deps`) — it
   checks the runner and says plainly whether it can start now.

You only need this if the runner will not start. If Wren runs
fine, nothing needs changing.

## The manual way (if the one-click installer does not work for you)

1. Check Python: `python3 --version` (Linux/Mac) or `python --version`
   (Windows). It must say 3.10 or newer.
2. Make a private Python folder (so Wren never touches your system Python):
   `python3 -m venv .venv` — on Linux, if that fails, install the venv
   package first (`sudo apt install python3.12-venv`, matching your Python
   version).
3. Check Wren works: `.venv/bin/python main.py status` (Linux/Mac) or
   `.venv\Scripts\python.exe main.py status` (Windows). It should print
   "Wren — Helper". No model needed for this step.
4. Get a model (starter model above) into `models/`.
5. Get a runner (The runner above — llama or GPT4All).
6. Check the brain: `run-wren.sh brain status` (or the .bat on Windows).

## What the installer does, exactly

1. Checks Python is 3.10+.
2. Makes `.venv` (Wren's own private Python folder).
3. Runs `main.py status` to prove Wren itself works.
4. Writes `run-wren.bat` and `run-wren.sh` launchers, plus
   `run-wren-gui.bat` / `run-wren-gui.sh` for the window.
4b. Offers to install Pillow from the bundled wheel in `wheels/`
    (the image library the avatar needs) — asked, never forced,
    no internet needed, Python 3.12 only. Without Pillow the
    avatar stays off and the chat still works.
5. Asks, then starts the starter-model download in the background
   (771 MB, resumable, size-checked) if you say yes. Wren works
   right away; the brain switches on when the download finishes.
   Say no and nothing downloads.
5a. Downloads the two small MiniLM memory models during install
    (~21 MB embedder + ~25 MB reranker, size-checked and
    hash-checked). They are what make memory search work properly.
    Without them retrieval falls back to fused order and says so
    plainly.
5b. Asks if you want Playwright installed (the browser library, tens
    of MB) and Wren's own built-in Chromium downloaded (one-time, a
    hundred-odd megabytes, never bundled in the zip). That browser is
    NOT logged in as you — it is for background reading only. Your own
    Chrome or Edge is still the path for your logged-in tabs. Say no
    and Wren still works; browser steps will say plainly that
    Playwright is missing until it is installed.
5g. Asks if you want ffmpeg installed — the free video program
    Wren's video maker uses to put explainer videos, music videos
    and slideshows together (pictures + voice + music into one
    mp4). One-time install, never bundled in the zip. Say no and
    Wren still works — video making will just say plainly that
    ffmpeg is missing. A failed ffmpeg install never stops the
    install itself.
6. Asks which runner you want — llama or GPT4All — with the
    CPU check's recommendation as the default answer, then
    installs the one you pick if you pick one. A runner that
    is already installed is kept and written down without
    asking again; a recorded runner that is gone is offered
    again. Llama: Windows: winget first, then the llama.cpp
    release ZIP; Linux/Mac: the build script, run if you pick
    it. GPT4All: pip-installs the gpt4all package into Wren's
    own private Python folder (the wheel is checked against
    its official checksum first — see tools/auto_install.py,
    GPT4ALL_WHEELS). The pick is written down in
    `self/runner.json` so the whole app knows which runner is
    installed. If the install cannot work, the install carries
    on and says so plainly. Say no and nothing is installed.

It never installs Ollama, and never changes anything outside this
folder. The runner and the starter model only download if you say
yes (the model in the background); the two small memory models
come with the install, always. Every other big download still
asks first.

## Honest notes

- **Linux path: tested here** (this sandbox, Python 3.12, full test suite
  passes from a clean copy).
- **Windows .bat: NOT run on real Windows yet.** The steps in it are the
  same ones in `WINDOWS.md` / `WINDOWS_CHECKLIST.md`, which are researched
  steps, not a proven Windows run. Your T430 is the real test.
- **Mac: NOT run on a real Mac.** The `.sh` installer is written for Mac
  too (same commands as Linux), but nobody has run it on a Mac yet.
  If it complains, tell Noor the exact line it stopped on.
- **Mac Gatekeeper (V33):** on a Mac, the first time you run Wren the
  Mac may stop it and say the developer cannot be verified — that is
  macOS Gatekeeper, not a broken download: Wren is not signed with
  an Apple developer certificate (there is no paid Apple account),
  so the Mac treats it as unknown. To clear it, right-click (or
  Control-click) `install-wren.sh` or `run-wren.sh` and choose Open,
  then Open again in the warning — that tells the Mac you trust this
  file. If the Mac still blocks a downloaded file, open a terminal
  in the Wren folder and run `xattr -d com.apple.quarantine
  install-wren.sh run-wren.sh` (that removes the "downloaded from
  the internet" mark), then try again. Only do this for files you
  got from Wren's own zip — never for a file you do not recognise.
- **Graphics cards — AMD/ROCm (V33):** Wren's graphics-card runner
  is built for NVIDIA cards (CUDA) and for Vulkan, which most AMD
  cards can use. AMD's ROCm path is NOT supported: on a computer
  with only an AMD card and no usable CUDA or Vulkan runner, Wren
  says so plainly and runs the brain on the CPU instead — slower,
  but it still works, and nothing is installed or faked to pretend
  otherwise. If you have an AMD card, pick Vulkan when the
  installer offers it; if Vulkan is not offered either, the CPU
  is the answer, and the installer says so.
- The brain is slow on weak hardware — that is honest, not broken. On the
  T430 the 1B model is usable and slow; that is expected.
- If anything stops, read what it printed — it says plainly what went
  wrong and what to do next. Then tell Noor.
- **Startup check:** every time Wren starts, it checks what it needs
  to run (the runner, the voice packages, the listening model, the
  memory models, the starter model, the Piper voice, the TitaNet
  model) and says plainly what is missing and what to do about it —
  quietly, only when something is missing. The two small memory
  models are fetched again by themselves when they are missing
  (small, checked by size and hash). Run it by hand any time with
  `run-wren.bat deps` (or `python3 main.py deps`).

## How to use Wren (after it works)

Wren is **command line**: you type a command, it prints the answer back.
No voice yet, no chat window — just typing, one command at a time.

**Where to type it:** open a terminal in the Wren folder.
- Windows: open the folder in File Explorer, click the address bar at the
  top, type `cmd`, press Enter.
- Linux / Mac: open a terminal and `cd` to the folder.

**The commands.** On Windows start each line with `run-wren.bat`; on
Linux/Mac start with `./run-wren.sh`. The words in quotes are yours.

| What you want | Type this |
|---|---|
| Ask Wren something (the main one) | `run-wren.bat talk "help me design a waterproof housing"` |
| See what is on or off | `run-wren.bat status` |
| See which brains are loaded | `run-wren.bat brain status` |
| Make the brain say something | `run-wren.bat brain generate --task chat --text "hello"` |
| Search what Wren remembers | `run-wren.bat memory search --text bridge` |
| List what Wren remembers | `run-wren.bat memory list` |
| Check Wren's memory is intact | `run-wren.bat memory verify` |
| What tools Wren has | `run-wren.bat check-tools` |
| What Wren is curious about | `run-wren.bat curiosity next` |
| Teach Wren a new skill | `run-wren.bat learn soldering` (it only proposes until you say so) |
| Support future apps | A quiet "💜 Donate — support future apps" row at the bottom of the Switches tab in the window, opening a small panel with a tap-to-copy Cash App handle; no pop-ups, no nagging |
| End-of-day review | `run-wren.bat review` |
| Soak-and-digest loop | `run-wren.bat soak status` / `soak on` / `soak off` |

**Tips:** put your words in quotes (`"..."`). One command, one answer.
If it says **NO BRAIN LOADED**, Wren is fine — it just has no model file
yet (see "The starter model" above), or the background download is
still running (see `models/.download-status.json` for how far along
it is).

## After it works — details

- Full details: `README.md` (what each phase added), `MODEL_GUIDE.md`
  (models), `BOUNDARIES.md` (what Wren will and will not do).
