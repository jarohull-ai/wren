#!/usr/bin/env python3
"""Wren — graphical version (the windowed app).

Run: python3 wren_gui.py

The command-line version (main.py) is untouched and keeps
working. This window calls the same modules the CLI calls —
talk, memory, voice, system sound, schematics, needs, SDR,
network, multi-model, soak — through the same functions, so
anything done here and anything done on the command line agree
with each other.

tkinter is standard library: bundled with Python on Windows. On
Linux it needs the python3-tk system package — if it is missing
this launcher says so plainly instead of crashing.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

if __name__ == "__main__":
    from gui.app import main
    raise SystemExit(main())
