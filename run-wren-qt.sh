#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
export WREN_ROOT="$ROOT"
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
# This CPU (Ryzen 7 3750H, AVX2 only) SIGILL-crashes on bin/llama-server
# (AVX-512 build); the generic build works for embedder/reranker.
export HELPER_LLAMA_SERVER="${HELPER_LLAMA_SERVER:-$ROOT/bin/llama-server-generic}"
# Terminal executor for /do: Goose on free Gemini (its config.yaml/key),
# Hermes (when selected) also on Gemini via WREN_HERMES_CLOUD_PROVIDER
# (key read by the bridge from self/api_keys.json, not stored here).
export WREN_TERMINAL_AGENT="${WREN_TERMINAL_AGENT:-goose}"
export WREN_HERMES_CLOUD_PROVIDER="${WREN_HERMES_CLOUD_PROVIDER:-gemini}"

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
