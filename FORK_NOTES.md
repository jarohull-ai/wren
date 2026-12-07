# Fork Notes (`jarohull-ai/wren`)

Small, independent fixes tested on a fresh Linux clone (Python 3.14) against `v40.8` (`8a419a1`).
Nothing in Wren's architecture or behavior was redesigned — feel free to cherry-pick or take anything that helps.

*(Note: our earlier `_clean_question` → `_clean_spark` fix was already resolved upstream in `v40.8` — awesome!)*

## Included fixes (also available as separate branches)

| # | Branch | Problem | Fix | Verification |
|---|---|---|---|---|
| 1 | [`docs/test-setup`](https://github.com/jarohull-ai/wren/tree/docs/test-setup) | Fresh clone cannot run `pytest` (`No module named pytest`, missing `pillow`/`numpy`). | Add `requirements-dev.txt`, `## Running the tests` in `README.md`, `.venv/` in `.gitignore`. | `5392` non-GUI tests collected in fresh `.venv`. |
| 2 | [`fix/offline-test-embedder`](https://github.com/jarohull-ai/wren/tree/fix/offline-test-embedder) | Unit tests calling `do_channel.decide()` spawn a real embedder server and wait 120s for `/health` before falling back to keywords. | Add `WREN_DISABLE_EMBEDDER` guard in `tools/vector_search.py` and enable it by default in `tests/conftest.py` (override with `WREN_DISABLE_EMBEDDER=0` for live tests). | `test_loop_handled_turn_is_skipped_by_the_review`: `120.49s` → `0.24s`. |
| 3 | [`fix/file-ops-deterministic-order`](https://github.com/jarohull-ai/wren/tree/fix/file-ops-deterministic-order) | `root.rglob("*")` in `tools/file_ops.py` returns filesystem-dependent order on Linux (unlike NTFS), failing `test_s1_bare_name_two_projects_asks_which_one`. | Sort `rglob("*")` results in `_find_file` and `_find_folder`. | `tests/test_adaptation.py`: `23 passed`. |
| 4 | [`fix/test-venv-pip-from-venv`](https://github.com/jarohull-ai/wren/tree/fix/test-venv-pip-from-venv) | `test_linux_default_is_venv_bin_python` fails when `pytest` itself is run from `.venv`. | Mock `sys.executable` to `/usr/bin/python3` inside that test. | `tests/test_venv_pip.py`: `12 passed`. |
| 5 | [`fix/fresh-clone-self-files`](https://github.com/jarohull-ai/wren/tree/fix/fresh-clone-self-files) | `test_doc_graph`, `test_handsfree`, and `test_system_audio` raise `FileNotFoundError` on a fresh clone because `self/*` is gitignored. | Guard `.read_bytes()` / `.read_text()` when `self/memories.json` or `self/switches.json` does not exist yet. | `95 passed, 3 skipped, 0 failed`. |

## Quick verification on this branch

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q \
  tests/test_adaptation.py \
  tests/test_agenda.py \
  tests/test_caring.py \
  tests/test_interests.py \
  tests/test_venv_pip.py \
  tests/test_always_listening.py
```
