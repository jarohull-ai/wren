# Rust and the Wren stack — what we use, where, and why

Single source of truth for "which technology runs where" in Wren, grounded
in this repository as of 2026-12-13. Keep it updated when the stack changes;
she (Wren) reads this instead of guessing from general knowledge.

## Current stack (verified against this tree)

| Layer | Technology | Where |
|---|---|---|
| Bridge / backend | Python (stdio JSON-lines bridge + `tools/` modules) | `tools/qt_bridge.py`, `tools/*.py`, `gui/*.py` |
| GUI | C++17 / Qt 6 + QML | `ui_qt/src/` (16 C++/header files, 6 QML files) |
| Executors (external) | Goose (native binary, a Rust project — not in this repo), Hermes (Python, external install) | invoked as subprocesses by the bridge |
| Chat model | Cloud LLM via `tools/cloud_api.py` (provider keys live only in local, git-ignored config) | outbound HTTPS from this machine |
| Local inference | Ollama (`llama-server` runner; generic build auto-selected on AVX2-only CPUs), optional LM Studio server | localhost |
| Memory | Python modules (`forever_memory`, `vector_search`, `lessons_memory`, `dialogue_state`) + Markdown Vault folder (Obsidian-compatible; the Obsidian app itself is optional) | local files |
| Web search/fetch | Public HTTP APIs (Wikipedia, arXiv, GitHub) + Lightpanda headless (external binary) with Playwright fallback | outbound HTTPS |
| Tests | pytest (tracked suite in `tests/`, quarantine config in `tests/conftest.py` on branch `core-tests`) | local |

Rust in this repo today: **none** — zero `.rs` files and no `Cargo.toml`
in tracked code (`git ls-files '*.rs' 'Cargo.toml'` is empty). A Rust
toolchain (rustc/cargo 1.100.x) is installed on the development machine,
so native components *can* be built here when justified.

## When we use Rust (decision rules)

1. **Measure first.** Rust is for new, performance-critical native
   components where profiling shows Python is the bottleneck (hot loops
   over large data: indexing, vector/text search, parsing). It is not a
   rewrite vehicle for the existing Python backend.
2. **Sidecar before FFI.** Prefer a small standalone Rust binary that
   the Python bridge talks to over stdio/HTTP (same pattern as the
   embedder `llama-server`) before considering in-process bindings.
3. **Promote like everything else.** Experiments live in `workbench/`
   first and enter the main tree only through the promotion gate:
   owner consent in chat -> isolated tests pass -> separate consent ->
   promotion commit. No exceptions for Rust code.
4. **No new surface without a consumer.** A Rust component needs a named
   Python caller and a test that fails without it.

## Wren's evaluated first candidate (2026-12-13 exchange)

Asked where Rust would make sense first, Wren proposed the
**memory-indexer / text-and-vector search hot path** — and immediately
qualified it: only once Python-side search measurably slows down at
large Vault sizes. At today's scale (single-digit-ms local embedding
searches, minute-scale agent tasks dominated by LLM/tool latency) the
verdict is **not yet**: keep Python, revisit when indexing latency is
actually observed in profiles or episode timings.

## Data flow and privacy (personal-data rules)

- **Leaves this machine:** chat prompts and tool results sent to the
  configured cloud LLM providers; web-search queries to public APIs;
  package/model downloads. Nothing else is uploaded.
- **Stays local:** memory files, lessons, Vault notes, embeddings via
  the local embedder, shell commands run by executors (gated by
  switches and the promotion gate), and this git repository. Pushes
  contain code, tests and docs only.
- **Secrets:** API keys exist only in local, git-ignored config
  (`self/api_keys.json` and equivalent). Never put keys, tokens,
  absolute home paths, or personal addresses into tracked files,
  examples, fixtures or commit messages.
- **Executors** (Goose/Hermes) run locally with the repo's shell-tool
  rules (no sudo/pacman, no `/etc`, targeted tests only, timeouts).

## How to verify the claims above

```bash
git ls-files '*.rs' 'Cargo.toml'      # expect: empty (no Rust in tree yet)
git ls-files '*.py' | wc -l           # backend size reference
git ls-files 'ui_qt/src/*.cpp' 'ui_qt/src/*.h' 'ui_qt/src/qml/*.qml'
grep -rn "from tools.memory_indexer import" tools tests   # real indexer users
```
