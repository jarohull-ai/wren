#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
export WREN_OLLAMA_MODEL="${WREN_OLLAMA_MODEL:-api:gemini:gemini-3.5-flash-lite}"
# This CPU (Ryzen 7 3750H, AVX2 only) SIGILL-crashes on bin/llama-server
# (AVX-512 build); the generic build works for embedder/reranker.
export HELPER_LLAMA_SERVER="${HELPER_LLAMA_SERVER:-$PWD/bin/llama-server-generic}"
export WREN_TERMINAL_AGENT="${WREN_TERMINAL_AGENT:-goose}"
export WREN_HERMES_CLOUD_PROVIDER="${WREN_HERMES_CLOUD_PROVIDER:-gemini}"
exec .venv/bin/python wren_gui.py "$@"
