# Wren — Linux Glass Edition (`fork/linux`)

A native Linux desktop frontend and workflow layer built **on top of Bunny's Wren engine** (`bunnyxoii/wren`), designed for Arch Linux / Omarchy / Hyprland — with **zero HTTP servers** and **100% compatibility** with Wren's `tools/` and `self/*.json` data files.

> **Huge thanks to [Bunny (`bunnyxoii`)](https://github.com/bunnyxoii/wren)** for building Wren with such a clean separation between its core (`tools/`, forever memory, doors, permissions, switches, Ollama backend) and the GUI. Because the core is so well decoupled, adding a native Qt6/QML frontend on Linux worked without changing Wren's philosophy or data format.

## Highlights

- **Native Qt6 / QML Glass UI** (`ui_qt/`, based on `ASTRA-UI-Template`) — frosted glass look, live accent/density/language (EN/PL) controls, **5-state animated avatar engine** (`WELCOME` → `IDLE`, `WORKING`, `ALERT`, `SLEEP`), persistent chat history (`self/qt_chat_history.json`), clickable `?` **Commands & Help** popup, and 3D launcher icons.
- **System Tray Integration** — native `QSystemTrayIcon` in the desktop bar: left-click toggles Show/Hide, closing the window hides cleanly to tray, right-click menu offers `Show / Hide Wren` and `Quit Wren`.
- **Zero HTTP / Zero Open Ports** — Qt launches `.venv/bin/python tools/qt_bridge.py` via `QProcess` and communicates over local `stdin`/`stdout` JSON-lines.
- **Live `WREN HEARTBEAT` Strip** — real-time CPU %, RAM %, Disk %, Ollama latency, battery % (on laptops), date/time, and proactive desktop alerts (`notify-send`) when thresholds are crossed — also exposed to Wren's live context.
- **UMBRA / Hermes-style Models & Voice Tab** — auto-detects local hardware (RAM, CPU, GPU), recommends matching local Ollama models (`gemma4:e4b-it-qat`, `gemma4:12b-it-qat`, etc.) with persistent one-click switching, includes an **Auto-Detect Cloud API Key bar** (`tools/cloud_api.py`, stored locally in `self/api_keys.json` with `chmod 600` — supports Gemini, Claude, OpenAI, OpenRouter, Groq, Grok), and provides neural (`edge-tts`) + offline (`piper`) voices with instant preview.
- **Interactive `Switches`, `Memory`, `Tasks` & `Vault` Tabs**:
  - `Switches` — live toggle of `self/switches.json` permissions.
  - `Memory` — live search / add / forget for `self/memories.json`.
  - `Tasks` — native `self/tasks.md` checklist (add, toggle open/done, delete), with open tasks injected into Wren's chat context.
  - `Vault` — lightweight **Obsidian-compatible `.md` browser & editor** reading/writing directly to `~/Documents/Obsidian Vault` (fallback `self/vault`, overridable via `WREN_VAULT_DIR`) with zero Electron overhead, plus quick `/note Title | Content` chat command and live vault awareness in chat.
- **Optional Goose Terminal Hands (`/do`)** — gated behind the `goose_hands` switch; opens an integrated frosted-glass live terminal panel inside Wren, streams non-interactive CLI execution line by line, auto-closes when finished, and reports the summary in chat.

## Demo

![Wren Linux Glass UI Preview](docs/wren-linux-preview.png)

- **Full 3-part demo video (3.3 MB, H.264)**: [docs/wren-linux-demo.mp4](docs/wren-linux-demo.mp4) — shows live Git audit in the integrated frosted-glass terminal, live `pytest` execution (`25 passed`), Forever Memory search/add, and the UMBRA/Hermes hardware & voice selector.

## Quick Start (Arch Linux / Omarchy)

```bash
sudo pacman -S qt6-base qt6-declarative qt6-5compat tk
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt pillow numpy vosk sounddevice playwright opencv-python-headless edge-tts
.venv/bin/playwright install chromium
./run-wren-qt.sh
```

Select another local Ollama model at launch if desired:

```bash
WREN_OLLAMA_MODEL=gemma4:12b-it-qat ./run-wren-qt.sh
```

### Global Hyprland Hotkey (`Super + W`)

Add to `~/.config/hypr/bindings.conf` (or `hyprland.conf`):

```ini
bind = SUPER, W, exec, ~/Work/wren/tools/toggle-wren-qt.sh
```

### Quick Chat Commands

- `/do <task>` — run local Linux / `workbench/` task via Goose
- `/web <url or query>` — browse URL (Playwright) or search web (`tools/research.py`)
- `/learn <topic>` — research online and save a Markdown knowledge card to `Wren-Knowledge/` in Vault
- `/worker <subtask>` — run 3-layer local Ollama micro-swarm with automated verification gate
- `/screen [question]` (or `👁` button) — capture screen (`grim`) + OCR (`tesseract`) and analyze
- `/remind HH:MM <text>` — schedule daily desktop + voice reminder (`self/schedule.json`)
- `/mail [jaro|wren] [unread|search <q>]` & `/mail send to | subject | body` — dual-profile local IMAP/SMTP
- `/note Title | Content` — save Markdown note directly to Obsidian Vault
