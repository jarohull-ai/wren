# PATCH_VECTOR_SEARCH.md — wiring smart (vector) memory search in

Feature 3 of Wren V6. Status: **built and tested, not yet wired
into the CLI or the GUI.** The engine lives in
`tools/vector_search.py`, the tests in
`tests/test_vector_search.py` (20 tests, all passing — see §7).
This file is the exact wiring for the coordinator: copy the
blocks below into the named files at the named anchors. Nothing
here edits `tools/forever_memory.py` further — the one additive
change it needed (a row whose embedding fails is skipped from
the vector leg only) is already in place, and the keyword path
is byte-for-byte unchanged when no embedder is present.

Do NOT wire smart search into the per-reply path
(`main.py:762`, `hits = fm.retrieve(store, a.text, top_k=3)` in
`cmd_talk`). A per-reply search would start the embedder server
on every reply; smart search is an on-demand action (CLI flag,
GUI toggle), and the batch job (`vector embed`) pre-embeds rows
so on-demand searches cost almost nothing. If per-reply smart
search is ever wanted, it needs its own design (a warm embedder
held across a session, with its RAM cost stated) — not a
one-line change here.

## 1. What exists already (do not rebuild)

- `tools/vector_search.py` — the whole engine, stdlib only:
  - `VectorEmbedder` — MiniLM GGUF via the pinned
    `bin/llama-server` (`--embedding --pooling mean`,
    127.0.0.1 only), context manager: started on entry,
    stopped on exit, never resident next to the chat brain.
    Also accepts `llama_cpp` when installed, never requires it.
    Callable, so it plugs straight into
    `fm.retrieve(store, query, embedder=...)`.
  - `EmbeddingCache` — plain JSON at `self/vector_cache.json`
    by default, keyed by a hash of the text. Derived data:
    deletable any time, rebuilds from stored rows.
  - `CachingEmbedder` — serves cached vectors first, caps NEW
    embeddings per search by tier (small 25 / standard 100 /
    large 500; batch 100 / 500 / 2000). Past the cap a row gets
    a zero vector: it stays keyword-retrievable, never invisible.
  - `smart_retrieve(store, query, top_k=5, embedder=None,
    cache=None, tier=None)` — returns
    `{"hits", "method", "status", "tier", "cap_new",
    "embedded_new", "cache_hits", "capped_rows"}`. With
    `embedder=None` it is exactly `fm.retrieve()` — same hits,
    same scores. It never raises for a missing or broken
    embedder: it returns keyword-only hits and says so in
    `"status"`.
  - `embed_unembedded(store, embedder, cache=None, tier=None)`
    — batch job: embeds live rows with no cached vector, in
    importance order, up to the tier batch cap. Returns counts
    plus `"status"`.
  - `status(models_dir=None, cache=None)` — plain-language
    status from the real disk: file present, GGUF-valid,
    checksum vs the tested file, server binary found.
  - `find_embedder_file()` / `load_embedder()` — env override
    `WREN_EMBEDDER_MODEL` (explicit file path) wins, then
    `models/all-MiniLM-L6-v2-Q4_K_M.gguf`, then the Q8_0 file.
- `tools/forever_memory.py` — already changed, additively:
  `retrieve()` now skips a row whose embedding raises (the row
  stays keyword-retrievable) instead of dropping the whole
  vector leg. No behaviour change when the embedder is None
  or healthy; all 123 existing `test_forever_memory.py` tests
  still pass.
- `MODEL_GUIDE.md` §12 "EMBEDDER" — the file, the source repo,
  the download command, the checksum, the tier caps.
- The model file itself (development/testing only, in
  `models/` — packaging NEVER ships `models/`):
  `models/all-MiniLM-L6-v2-Q4_K_M.gguf`, 20,999,104 bytes,
  sha256 `2ec4cee28a27a9c973d5f5230930d6ef6e52694bd2bc71be26a9bef5b1d755e6`,
  from `second-state/All-MiniLM-L6-v2-Embedding-GGUF`.

## 2. CLI wiring — `main.py`

### 2a. Import — anchor: `main.py:26`, line
`from tools import forever_memory as fm`

Add directly after it:

```python
from tools import vector_search as vs
```

### 2b. Parser — anchor: `main.py:1985-1992`

Current code (verified):

```python
    m = sub.add_parser("memory")
    m.add_argument("op", choices=["list", "add", "verify", "search",
                                  "cold", "forget", "people", "importance"])
    m.add_argument("--kind", default="fact")
    m.add_argument("--text", default="")
    m.add_argument("--name", default=None,
                   help="person name for: memory people --name <name> "
                        "(forget that person)")
```

Change to (two additions: `"vector"` op, `--smart` flag):

```python
    m = sub.add_parser("memory")
    m.add_argument("op", choices=["list", "add", "verify", "search",
                                  "cold", "forget", "people", "importance",
                                  "vector"])
    m.add_argument("--kind", default="fact")
    m.add_argument("--text", default="")
    m.add_argument("--smart", action="store_true",
                   help="memory search --smart: search by meaning as "
                        "well as words (needs the embedder model, "
                        "MODEL_GUIDE.md, EMBEDDER). Without it, "
                        "search is keyword-only.")
    m.add_argument("--name", default=None,
                   help="person name for: memory people --name <name> "
                        "(forget that person)")
```

No dispatch change is needed: `main.py:2217-2218`
(`if a.cmd == "memory": return cmd_memory(a)`) already routes
every `memory` op to `cmd_memory`.

### 2c. `memory search --smart` — anchor: `main.py:489`
(`cmd_memory`), search branch `main.py:507-535`. Current code
(verified, lines 507-535):

```python
    if a.op == "search":
        store = fm.load_memories()
        _heal_legacy(store)
        hits = fm.retrieve(store, a.text, top_k=5)
        if not hits:
            print("I don't know — nothing relevant stored.")
            return 0
        ...
        for h in hits:
            row = h["row"]
            print(f"[{h['score']:.3f}] {row['text']} "
                  f"({row.get('valid_from', '')}, {row['kind']}, "
                  f"{row['status']})")
        return 0
```

Replace the branch with this (same output shape, plus one
status line; the recall bookkeeping is untouched):

```python
    if a.op == "search":
        store = fm.load_memories()
        _heal_legacy(store)
        if getattr(a, "smart", False):
            cache = vs.EmbeddingCache()
            try:
                with vs.load_embedder() as emb:
                    result = vs.smart_retrieve(
                        store, a.text, top_k=5, embedder=emb,
                        cache=cache)
            except vs.EmbedderError as e:
                print(e)
                result = vs.smart_retrieve(store, a.text, top_k=5)
            print(result["status"])
            hits = result["hits"]
        else:
            hits = fm.retrieve(store, a.text, top_k=5)
        if not hits:
            print("I don't know — nothing relevant stored.")
            return 0
        # Signal 1 (recall/use): rows shown to the owner teach the
        # judge their topic words matter. note_recall does the
        # record_access call itself and counts a new day only once.
        profile = fm.load_profile()
        recalled = False
        for h in hits:
            if fm.note_recall(store, h["row"]["id"], profile):
                recalled = True
        if recalled:
            _try_save(lambda: fm.save_memories(store), "memories")
            _try_save(lambda: fm.save_profile(profile),
                      "the learned importance profile")
        for h in hits:
            row = h["row"]
            print(f"[{h['score']:.3f}] {row['text']} "
                  f"({row.get('valid_from', '')}, {row['kind']}, "
                  f"{row['status']})")
        return 0
```

Notes for the coordinator:
- `vs.load_embedder()` raises `EmbedderError` (plain message)
  when no model file is on disk; the `except` prints it and
  falls through to keyword-only — never a traceback, never a
  crash. A corrupt file raises the same way, before any server
  starts (GGUF magic + size check in `VectorEmbedder`).
- The `with` block stops the server when the search is done.
  The embedder is never left running.
- `--smart` without a model file still searches (keyword-only)
  and says why. That is the honest behaviour, not an error.

### 2d. `memory vector` status + batch embed — anchor: same
`cmd_memory` function, `main.py:489`. Insert a new branch
before the `b = blocked()` line (line 570 in the current
file; the branch must sit with the other read-only branches
`list` / `verify` / `search` / `cold`, above the Private Mode
gate, because it writes nothing except the embedding cache):

```python
    if a.op == "vector":
        info = vs.status(cache=vs.EmbeddingCache())
        print(info["status"])
        print(f"  model file: {info['file'] or 'not downloaded'}")
        print(f"  dimensions: {info['dims']}")
        print(f"  cached vectors: {info['cached_vectors']}")
        print(f"  llama-server found: "
              f"{'yes' if info['server_found'] else 'no'}")
        if a.text.strip().lower() == "embed":
            try:
                with vs.load_embedder() as emb:
                    done = vs.embed_unembedded(
                        fm.load_memories(), emb,
                        cache=vs.EmbeddingCache())
            except vs.EmbedderError as e:
                print(e)
                return 0
            print(done["status"])
        else:
            print("  To pre-embed stored rows for faster smart "
                  "search: python3 main.py memory vector "
                  "--text embed")
        return 0
```

Commands this enables:
- `python3 main.py memory vector` — status only.
- `python3 main.py memory vector --text embed` — batch-embed
  uncached live rows (tier batch cap applies).
- `python3 main.py memory search --smart --text "..."` — smart
  search; `python3 main.py memory search --text "..."` stays
  keyword-only, unchanged.

## 3. GUI wiring — `gui/app.py`, Memory tab

### 3a. Import — anchor: `gui/app.py:48`, line
`from tools import forever_memory as fm`

Add directly after it:

```python
from tools import vector_search as vs
```

### 3b. Toggle + status line — anchor: `gui/app.py:981-1018`,
`_build_memory`. Current top of the method (verified):

```python
    def _build_memory(self):
        f = self._tab("Memory")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Search:").pack(side="left")
        self.mem_query = ttk.Entry(top, width=50)
        self.mem_query.pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(top, text="Search",
                   command=self._memory_search).pack(side="left")
        ttk.Button(top, text="List all",
                   command=self._memory_list).pack(side="left", padx=4)
        ttk.Button(top, text="People",
                   command=self._memory_people).pack(side="left")
        ttk.Button(top, text="Curiosities",
                   command=self._memory_curiosities).pack(side="left",
                                                          padx=4)
```

Add after the Curiosities button, before `self.mem_out`:

```python
        self.mem_smart = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Smart search",
                        variable=self.mem_smart).pack(side="left",
                                                      padx=4)
        self.mem_vector_status = ttk.Label(
            f, text="", wraplength=900, justify="left")
        self.mem_vector_status.pack(fill="x")
        self._refresh_vector_status()
```

And add this method next to `_memory_search` (anchor:
`gui/app.py:1019`):

```python
    def _refresh_vector_status(self):
        try:
            info = vs.status()
        except Exception:
            info = {"status": "Smart search status could not be "
                              "checked — keyword-only search still "
                              "works."}
        self.mem_vector_status.config(text=info["status"])
```

Call `self._refresh_vector_status()` at the end of
`_memory_search` too, so the line updates after a search
embeds new rows (the cached-vector count moves).

### 3c. Smart search in the GUI — anchor: `gui/app.py:1019-1042`,
`_memory_search`. Current core (verified, lines 1025-1026):

```python
        try:
            store = fm.load_memories()
            hits = fm.retrieve(store, q, top_k=5)
        except Exception as e:
```

Replace those two lines with:

```python
        try:
            store = fm.load_memories()
            if self.mem_smart.get():
                cache = vs.EmbeddingCache()
                try:
                    with vs.load_embedder() as emb:
                        result = vs.smart_retrieve(
                            store, q, top_k=5, embedder=emb,
                            cache=cache)
                except vs.EmbedderError as e:
                    self._show_text(self.mem_out, str(e) + "\n\n"
                                    "Searching by keywords only.")
                    result = vs.smart_retrieve(store, q, top_k=5)
                hits = result["hits"]
                self.mem_vector_status.config(text=result["status"])
            else:
                hits = fm.retrieve(store, q, top_k=5)
        except Exception as e:
```

Notes for the coordinator:
- The GUI search runs on the UI thread today; a smart search
  starts a server (~0.5 s here, slower on a weak machine) and
  should ideally run in a background thread with the button
  disabled while it runs. That threading change is deliberately
  NOT in this patch — it belongs to whoever wires the GUI, and
  the patch above works correctly without it (it just blocks
  the window briefly, like a slow keyword search on a huge
  store would).
- The toggle is per-search, not a stored setting: no switch
  is added by this patch (see §4). If the toggle state should
  persist, that is a switch decision, not a widget one.

## 4. Proposed switch (NOT added — for the coordinator to decide)

Wren's standing pattern is OFF by default, and this proposal
keeps it. Rationale for OFF: smart search starts a server
process and, on first use, embeds every stored row (capped
by tier, but still real work on a weak machine). Nothing
should spend that without the owner choosing it — and the
`--smart` flag / GUI checkbox already let the owner choose
it per search. ON-by-default would also change every
`memory search` and every GUI search for owners who never
asked for it.

Proposed, if a persistent switch is wanted at all:

- Key: `"smart_search"`, default `False`.
- `main.py` `_DEFAULT_SWITCHES` (anchor: `main.py:67-79`) —
  add `"smart_search": False,` to the dict.
- `gui/switches_info.py` `_DEFAULTS` (anchor:
  `gui/switches_info.py:31-43`) — add `"smart_search": False,`.
- `gui/switches_info.py` `SWITCHES` tuple (anchor:
  `gui/switches_info.py:44`, entries run to ~line 139) — add:
  ```python
    {"key": "smart_search",
     "label": "Smart search (search by meaning)",
     "explanation": "Memory search also matches what words mean, "
                    "not just the words themselves, so a fact stored "
                    "one way is found by a question worded another "
                    "way. Needs the embedder model downloaded once "
                    "(MODEL_GUIDE.md, EMBEDDER); without it, search "
                    "stays keyword-only and says so. The embedder "
                    "runs only for a search, then stops. Turn it off "
                    "on a weak machine — keyword search still works."},
  ```
- Behaviour if added: the CLI `--smart` flag and the GUI
  checkbox keep working per search; the switch, when ON, makes
  plain `memory search` / GUI search smart by default (same
  code path, `embedder` loaded when the switch is on and the
  file is present, keyword-only otherwise). Private Mode OFF
  still blocks memory writes as today; smart search reads
  memory only, but it does write the embedding cache — that
  cache write must also be skipped while Private Mode is on
  (pass no cache / a `_MemoryCache` in that case; the search
  still works, it just re-embeds next time).

My recommendation: **ship the flag + checkbox first, no
switch.** The per-search choice is enough until someone asks
for a persistent default. If the coordinator disagrees, the
block above is the exact addition.

## 5. What the coordinator must NOT do

- Do not bundle `models/` in the zip. The embedder file is a
  download-once file; the zip must stay model-free, like the
  brain and vision models.
- Do not wire smart search into `cmd_talk` (`main.py:762`)
  or any per-reply path (see the note at the top of this file).
- Do not "fix" the tier caps upward without measuring on the
  weak machine first. Small-tier 25/search exists because a
  first smart search on a big store would otherwise embed
  everything at once.
- Do not add ONNX or any second embedder runtime. The design
  decision (GGUF via llama-server, no AVX2 assumption) is in
  `tools/vector_search.py` and `MODEL_GUIDE.md` §12.

## 6. How to verify the wiring (after applying §2–§3)

```bash
# No model file: both commands work, both say keyword-only.
python3 main.py memory vector
python3 main.py memory search --smart --text "getting up at dawn is miserable"
# With models/all-MiniLM-L6-v2-Q4_K_M.gguf on disk:
python3 main.py memory vector --text embed
python3 main.py memory search --smart --text "getting up at dawn is miserable"
# The second search should find the stored row "I hate mornings"
# (seed it first with: python3 main.py memory add --kind fact
#  --text "I hate mornings" — or any row worded one way and asked
#  another way, with no shared keyword).
python3 -m pytest tests/test_vector_search.py tests/test_forever_memory.py -q
```

## 7. Test evidence (this worker, 2026-11-08)

- `tests/test_vector_search.py`: **20 passed** (16 fake-embedder
  / fallback / cache / tier-cap / corrupt-file tests that run
  with no model, plus 5 real-model tests — dims, determinism,
  server start/stop, cache reuse, batch embed — that run
  because the model file is present in this tree and skip
  cleanly when it is absent).
- Key proof, real model: stored `"I hate mornings"`, queried
  `"getting up at dawn is miserable"` (zero shared content
  words — asserted in the test). Keyword search returns `[]`;
  smart search returns the row as the top hit. Cosine between
  the two wordings measured 0.532; distractors measured lower.
- `tests/test_forever_memory.py`: **123 passed** (unchanged
  keyword behaviour confirmed).
- Full suite: run at the end of this task — see the worker's
  report for the final count.
- Live measurements on this machine (4-core desktop CPU,
  ~8 GiB RAM, `standard` tier): embedder server healthy in
  ~0.5 s; 7 short texts embedded in ~0.02 s; 384-dim vectors;
  same text embeds identically twice.

## 8. Honest limits (what is NOT proven here)

- **Weak hardware is unproven.** Everything above ran on this
  desktop-class sandbox. On a 3.4 GiB RAM phone-class machine
  or the Ivy Bridge T430, the server start and the first
  embedding batch will be slower — how much slower was not
  measured. The tier caps exist for exactly that case, and
  the `small` tier was chosen from RAM, not from a timing
  run. The T430/phone run is still needed before this is
  called proven there.
- **The GUI threading note in §3c.** The patch works on the UI
  thread; a slow first search will briefly freeze the window.
- **No per-reply smart search.** Deliberately not wired (see
  top of this file). Talk stays keyword-only until a session
  -warm embedder design exists.
- **The cache file grows with the store** (~1.5 KB of JSON per
  row at 384 floats). At 10,000 rows that is ~15 MB of plain
  JSON. Deleting it is always safe; no pruning job exists yet.
- **Q8_0 is a fallback, not a tested file.** Only the Q4_K_M
  file was downloaded and measured. The Q8_0 filename/repo in
  `MODEL_GUIDE.md` §12 and `vector_search.py` follow the
  publisher's pattern from the design doc; its checksum was
  not verified here.
