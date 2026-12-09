#!/usr/bin/env bash
# Toggle / focus Wren Qt6 Glass Edition on Hyprland (bind = SUPER, W, exec, ...)
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if pgrep -x wren-qt >/dev/null 2>&1; then
    if command -v hyprctl >/dev/null 2>&1; then
        hyprctl dispatch focuswindow "class:wren-qt" >/dev/null 2>&1 || true
    fi
else
    exec "$DIR/run-wren-qt.sh" >/dev/null 2>&1 &
fi
