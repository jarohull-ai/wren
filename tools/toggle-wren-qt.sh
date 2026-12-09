#!/usr/bin/env bash
# Toggle / focus Wren Qt6 Glass Edition on Hyprland (bind = SUPER, W, exec, ...)
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if command -v hyprctl >/dev/null 2>&1 && hyprctl clients -j 2>/dev/null | grep -q '"class": "wren-qt"'; then
    hyprctl dispatch focuswindow "class:wren-qt" >/dev/null 2>&1 || true
    exit 0
fi

# If Wren is running hidden in tray (no Hyprland window), close the hidden copy
# cleanly so clicking the dock/launcher always opens a visible window without duplicates.
if pgrep -x wren-qt >/dev/null 2>&1; then
    pkill -TERM -x wren-qt >/dev/null 2>&1 || true
    sleep 0.4
fi

setsid -f "$DIR/run-wren-qt.sh" >/dev/null 2>&1
