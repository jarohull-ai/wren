# Wren — Linux Glass Edition (`fork/linux`)

A native Linux desktop frontend and workflow layer built **on top of Bunny's Wren engine** (`bunnyxoii/wren`), designed for Arch Linux / Omarchy / Hyprland — with **zero HTTP servers** and **100% compatibility** with Wren's `tools/` and `self/*.json` data files.

> **Huge thanks to [Bunny (`bunnyxoii`)](https://github.com/bunnyxoii/wren)** for building Wren with such a clean separation between its core (`tools/`, forever memory, doors, permissions, switches, Ollama backend) and the GUI. Because the core is so well decoupled, adding a native Qt6/QML frontend on Linux worked without changing Wren's philosophy or data format.

## Highlights

- **Native Qt6 / QML Glass UI** (`ui_qt/`, based on `ASTRA-UI-Template`) — frosted glass look, live accent/density/language (EN/PL) controls, 2-state animated avatar (`idle` / `talking`), and 3D launcher icons.
- **Zero HTTP / Zero Open Ports** — Qt launches `.venv/bin/python tools/qt_bridge.py` via `QProcess` and communicates over local `stdin`/`stdout` JSON-lines.
- **Live `WREN HEARTBEAT` Strip** — real-time CPU %, RAM %, Ollama latency, battery % (on laptops), date/time, and proactive desktop alerts (`notify-send`) when thresholds are crossed — also exposed to Wren's live context.
- **UMBRA / Hermes-style Models & Voice Tab** — auto-detects local hardware (RAM, CPU, GPU), recommends matching local Ollama models (`gemma4:e4b-it-qat`, `gemma4:12b-it-qat`, etc.) with one-click switching, and provides neural (`edge-tts`) + offline (`piper`) voices with instant preview.
- **Interactive `Switches` & `Memory` Tabs** — live toggle of `self/switches.json` permissions and live search / add / forget for `self/memories.json`.
- **Optional Goose Terminal Hands (`/do`)** — gated behind the `goose_hands` switch; opens an integrated frosted-glass live terminal panel inside Wren, streams execution line by line, auto-closes when finished, and reports the summary in chat.

## Demo

![Wren Linux Glass UI Preview](docs/wren-linux-preview.png)

- **Full 3-part demo video (3.3 MB, H.264)**: [docs/wren-linux-demo.mp4](docs/wren-linux-demo.mp4) — shows live Git audit in the integrated frosted-glass terminal, live `pytest` execution (`25 passed`), Forever Memory search/add, and the UMBRA/Hermes hardware & voice selector.

## Quick Start (Arch Linux / Omarchy)

```bash
sudo pacman -S qt6-base qt6-declarative qt6-5compat tk
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt pillow numpy
./run-wren-qt.sh
```

Select another local Ollama model at launch if desired:

```bash
WREN_OLLAMA_MODEL=gemma4:12b-it-qat ./run-wren-qt.sh
```
