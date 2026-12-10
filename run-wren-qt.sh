#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
export WREN_ROOT="$ROOT"
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

# Prevent two GUI/bridge pairs from loading the local model concurrently.
LOCK_FILE="/tmp/wren-qt-${UID}.lock"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "Wren is already running; refusing a duplicate instance." >&2
    exit 0
fi

BIN="$ROOT/ui_qt/build/wren-qt"
if [ ! -x "$BIN" ]; then
    mkdir -p "$ROOT/ui_qt/build"
    (cd "$ROOT/ui_qt/build" && qmake6 ../astra-ui-template.pro && make -j"$(nproc)")
fi
exec "$BIN" "$@"
