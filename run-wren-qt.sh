#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
export WREN_ROOT="$ROOT"
export WREN_REASONER_PLUGIN="${WREN_REASONER_PLUGIN:-/home/jaro/lisp-reasoner/target/debug/reasoner_plugin}"
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

BIN="$ROOT/ui_qt/build/wren-qt"
if [ ! -x "$BIN" ]; then
    mkdir -p "$ROOT/ui_qt/build"
    (cd "$ROOT/ui_qt/build" && qmake6 ../astra-ui-template.pro && make -j"$(nproc)")
fi
exec "$BIN" "$@"
