#!/bin/sh
# One-click installer for Wren (Noor's Helper AI). Linux and Mac.
# Double-click it in your file manager, or run: ./install-wren.sh
# It checks Python, sets Wren up in its own private folder, proves Wren
# works, and writes run-wren.sh for you. The brain installs itself:
# the runner during install, the starter model downloading in the
# background afterwards. Other big downloads still ASK first.
# Nothing else is forced.
cd "$(dirname "$0")"
if command -v python3 >/dev/null 2>&1; then
  exec python3 install.py "$@"
elif command -v python >/dev/null 2>&1; then
  exec python install.py "$@"
else
  echo "Python is not installed on this computer, so Wren cannot be set up yet."
  echo "Install Python 3.12 (on Linux: your system's package manager; on a Mac: https://www.python.org/downloads/), then run this file again."
  exit 1
fi
