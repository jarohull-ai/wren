#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
export WREN_OLLAMA_MODEL="${WREN_OLLAMA_MODEL:-gemma4:e4b-it-qat}"
export WREN_REASONER_PLUGIN="${WREN_REASONER_PLUGIN:-/home/jaro/lisp-reasoner/target/debug/reasoner_plugin}"
exec .venv/bin/python wren_gui.py "$@"
