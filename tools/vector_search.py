"""Vector / smart memory search for Wren V6 (feature 3).

The forever store's retrieval (tools/forever_memory.py) already
fuses two legs — BM25 keyword + vector — with RRF(k=60), MMR
(lambda=0.75), then a query-time score (0.45 relevance + 0.30
importance + 0.15 frequency + 0.10 confidence) with NO age term.
What was missing was the vector leg itself: ``retrieve()`` took
an optional embedder callable and defaulted to keyword-only.
This module supplies that callable, for real.

The embedder
------------
``all-MiniLM-L6-v2`` as a GGUF file, run through the same
llama.cpp path the brain already uses — the pinned
``bin/llama-server`` binary, started with ``--embedding`` and
``--pooling mean``, on 127.0.0.1 only, loaded for the search
(or the batch) and stopped afterwards. It is never resident
alongside the chat brain, and it is never a load-at-startup
dependency: no embedder file, no server, no crash — retrieval
falls back to the keyword path and says so plainly.

Why llama-server and not ONNX: the tiered-memory design this
follows records that prebuilt ONNX Runtime
assumes AVX2 and dies with SIGILL on the Ivy Bridge machine
this project also targets, while llama.cpp dispatches on the
CPU features actually present. Wren already ships llama-server
and already starts it per generation; this module reuses that
binary and that pattern instead of adding a second native
runtime. ``llama_cpp`` (the Python binding) is accepted too
when it happens to be installed, but it is never required.

The model file is NOT bundled and NOT in the zip. It is
downloaded once by the owner (see MODEL_GUIDE.md, "EMBEDDER")
into ``models/``. For development and tests it may sit in the
tree's ``models/``; packaging never ships ``models/``.

When no embedder is present, retrieval falls back to the
existing keyword path and says so plainly — never a silent
downgrade, never a crash. When the embedder file is corrupt,
or the server fails to start, the same fallback applies and
the memory file is never touched: a broken embedder can cost
a search its vector leg, never a stored row.

Tier scaling (weak machines)
----------------------------
Embedding every stored row on every search would be fine on
a strong machine and rude on a weak one, so the work is
capped by tier, from measured RAM:

  small    (< 4 GiB RAM):  at most 25 NEW embeddings per search,
                           batch jobs embed at most 100 rows a run
  standard (4–16 GiB):    at most 100 new embeddings per search,
                           batch jobs embed at most 500 rows a run
  large    (> 16 GiB):    at most 500 new embeddings per search,
                           batch jobs embed at most 2000 rows a run

"New" is the operative word: embeddings are cached in a plain
JSON file (``self/vector_cache.json`` by default, keyed by a
hash of the text), so a second search re-embeds nothing it
already embedded. A row that has not been embedded yet — for
example because the small-tier cap was reached — stays
keyword-retrievable; it is never invisible and never dropped.
The cap is reported in every search result, so the owner can
see it instead of guessing why a row was missed.

Stdlib only. No network beyond 127.0.0.1, no model download
here, no personal names, genderless language throughout.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import time
import unicodedata
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# Model identity — the one file to download, and where it comes from
# ---------------------------------------------------------------------------

BASE = Path(__file__).resolve().parent.parent
MODELS_DIR = BASE / "models"
SELF_DIR = BASE / "self"
DEFAULT_CACHE_PATH = SELF_DIR / "vector_cache.json"

EMBEDDER_FILENAME = "all-MiniLM-L6-v2-Q4_K_M.gguf"
EMBEDDER_REPO = "second-state/All-MiniLM-L6-v2-Embedding-GGUF"
EMBEDDER_FILENAME_Q8 = "all-MiniLM-L6-v2-Q8_0.gguf"
EMBEDDER_REPO_Q8 = "leliuga/all-MiniLM-L6-v2-GGUF"
EMBEDDER_DIMS = 384
EMBEDDER_CONTEXT = 512
# sha256 of the Q4_K_M file as downloaded for development/testing
# (2026-11-08, 20,999,104 bytes). A download that does not match
# this hash is not the file this module was tested against — say
# so, do not silently trust it. The hash is checked only by
# status(); loading never refuses a file on hash alone, because
# the publisher may re-quantise; the GGUF magic + a live embed
# are the load-time checks.
EMBEDDER_SHA256 = (
    "2ec4cee28a27a9c973d5f5230930d6ef6e52694bd2bc71be26a9bef5b1d755e6"
)
EMBEDDER_DOWNLOAD_HINT = (
    "huggingface-cli download %s --include \"%s\" "
    "--local-dir models/ --local-dir-use-symlinks False"
    % (EMBEDDER_REPO, EMBEDDER_FILENAME)
)

# ---------------------------------------------------------------------------
# Tier caps — see the module docstring. "New" embeddings only;
# cached rows cost nothing and are never capped.
# ---------------------------------------------------------------------------

TIER_CAPS = {
    # tier: (max new embeddings per search, max rows per batch run)
    "small": (25, 100),
    "standard": (100, 500),
    "large": (500, 2000),
}
EMBED_BATCH_SIZE = 32  # texts per /v1/embeddings request


class EmbedderError(Exception):
    """The embedder could not be loaded or could not run. Plain
    language, safe to show: it never carries a stored memory."""


# ---------------------------------------------------------------------------
# Machine tier — from measured RAM, never assumed
# ---------------------------------------------------------------------------


def _total_ram_bytes() -> int | None:
    """Total physical RAM in bytes, or None when it cannot be
    measured. Linux reads /proc/meminfo; anything else tries
    sysconf; unknown stays unknown (never guessed)."""
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    return int(parts[1]) * 1024
    except Exception:
        pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            return pages * page_size
    except Exception:
        pass
    return None


def machine_tier(ram_bytes: int | None = None) -> str:
    """'small' / 'standard' / 'large' from measured RAM. Unknown
    RAM fails safe to 'small' — a weak machine is never asked
    to do a strong machine's work on a guess."""
    if ram_bytes is None:
        ram_bytes = _total_ram_bytes()
    if ram_bytes is None:
        return "small"
    gib = ram_bytes / (1024 ** 3)
    if gib < 4:
        return "small"
    if gib <= 16:
        return "standard"
    return "large"


def tier_caps(tier: str | None = None) -> tuple[int, int]:
    """(max new embeddings per search, max rows per batch run)
    for the tier. An unknown tier name falls back to small."""
    return TIER_CAPS.get(tier or machine_tier(), TIER_CAPS["small"])


# ---------------------------------------------------------------------------
# Finding the model file
# ---------------------------------------------------------------------------


def find_embedder_file(models_dir: str | Path | None = None) -> Path | None:
    """The embedder GGUF on disk, or None. Order: the
    WREN_EMBEDDER_MODEL env var (an explicit file path, for
    tests and for a model kept outside models/), then the Q4_K_M
    file in models/, then the Q8_0 file in models/. Never
    downloads anything, never guesses a filename."""
    env = os.environ.get("WREN_EMBEDDER_MODEL", "").strip()
    if env:
        candidate = Path(env).expanduser()
        if candidate.is_file():
            return candidate
    base = Path(models_dir) if models_dir is not None else MODELS_DIR
    for name in (EMBEDDER_FILENAME, EMBEDDER_FILENAME_Q8):
        candidate = base / name
        if candidate.is_file():
            return candidate
    return None


def _is_gguf(path: Path) -> bool:
    """Cheap corrupt-file check before any server is started:
    the GGUF magic bytes plus a plausible size. A file that
    fails this is corrupt (or not a GGUF at all) and is refused
    with a plain message instead of a server crash log."""
    try:
        if path.stat().st_size < 1024 * 1024:
            return False
        with open(path, "rb") as fh:
            return fh.read(4) == b"GGUF"
    except Exception:
        return False


def _sha256(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# The embedder — llama-server in embedding mode, localhost only
# ---------------------------------------------------------------------------


def _find_server_binary() -> str | None:
    """The llama-server binary, reusing the runner's own lookup
    (bin/llama-server, env var, PATH) so this module never
    invents a second search order. Returns None when no binary
    is found — that is a plain error, never a download."""
    try:
        from tools import runner

        found = runner.find_server()
        if found:
            return found["path"]
    except Exception:
        pass
    for candidate in (BASE / "bin" / "llama-server",
                      BASE / "bin" / "llama-server.exe"):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("llama-server") or shutil.which("llama")


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class VectorEmbedder:
    """A MiniLM GGUF embedder, served by llama-server in
    embedding mode. Use as a context manager — the server is
    started on entry and stopped on exit, so it is never left
    running and never sits resident next to the chat brain.

    The instance is also callable: ``embedder(text)`` returns
    one 384-float list, so it plugs straight into
    ``forever_memory.retrieve(store, query, embedder=...)``.
    """

    def __init__(self, model_path: str | Path | None = None,
                 models_dir: str | Path | None = None,
                 server_binary: str | None = None,
                 threads: int | None = None,
                 startup_timeout_s: float = 120.0):
        if model_path is None:
            model_path = find_embedder_file(models_dir)
        if model_path is None:
            raise EmbedderError(
                "No embedder model file found in models/. Smart "
                "search needs %s (download once, see MODEL_GUIDE.md, "
                "\"EMBEDDER\"). Searching by keywords only until it "
                "is downloaded." % EMBEDDER_FILENAME)
        self.model_path = Path(model_path)
        self.server_binary = server_binary
        self.threads = threads if threads is not None else min(
            os.cpu_count() or 4, 4)
        self.startup_timeout_s = startup_timeout_s
        self._proc: subprocess.Popen | None = None
        self._port: int | None = None
        self._log_path: str | None = None
        self._log_file = None  # the server's own log file, when open
        self._llama_cpp = None  # llama_cpp binding, when installed
        self.dims = EMBEDDER_DIMS

    # -- lifecycle ----------------------------------------------------

    def __enter__(self) -> "VectorEmbedder":
        if not self.model_path.is_file():
            raise EmbedderError(
                "Embedder model file is missing: %s. Searching by "
                "keywords only." % self.model_path)
        if not _is_gguf(self.model_path):
            raise EmbedderError(
                "Embedder model file %s does not look like a GGUF "
                "file (wrong magic bytes or too small) — it may be "
                "corrupt or an interrupted download. Delete it and "
                "download it again; searching by keywords only "
                "until then." % self.model_path.name)
        # llama_cpp, when installed, is the lighter path (no
        # subprocess). It is never required: the server path
        # below is the one this project ships and tests.
        try:
            from llama_cpp import Llama  # type: ignore
        except Exception:
            # Not installed, or installed but broken (a native
            # load failure, a bad __init__): the server path
            # below runs instead of surfacing a raw error here.
            # The old code caught ImportError only, so any other
            # import failure escaped as a raw exception instead
            # of the EmbedderError every caller expects.
            Llama = None
        if Llama is not None:
            try:
                self._llama_cpp = Llama(
                    model_path=str(self.model_path), embedding=True,
                    pooling_type="mean", n_ctx=EMBEDDER_CONTEXT,
                    verbose=False)
                return self
            except Exception as e:
                self._llama_cpp = None
                raise EmbedderError(
                    "The embedder model %s could not be loaded "
                    "(%s). Searching by keywords only."
                    % (self.model_path.name, e))
        from tools import runner
        model_problem = runner.check_model_file(self.model_path)
        if model_problem is not None:
            raise EmbedderError(
                model_problem + " Searching by keywords only.")
        server = self.server_binary or _find_server_binary()
        if not server:
            raise EmbedderError(
                "No llama-server binary found (bin/llama-server), "
                "so the embedder cannot run. Searching by keywords "
                "only.")
        # Remembered runner (hardware swap): this chip already
        # proved the fast runner crashes — start on the plain
        # runner straight away, no probe, no crash. Only when
        # the caller did not name a binary explicitly.
        server_is_generic = False
        if self.server_binary is None:
            try:
                from tools import hardware as _hw
                if _hw.preferred_runner(BASE) == "generic":
                    generic = runner.find_generic_server()
                    if generic is not None:
                        server = generic["path"]
                        server_is_generic = True
            except Exception:
                pass
        # Two attempts, not one: the second is only for the
        # chip-crash fallback (the fast runner dies, the plain
        # runner is tried once). Any other failure raises on
        # the first attempt, exactly as before.
        for _attempt in (1, 2):
            self._port = _free_port()
            cmd = [server, "-m", str(self.model_path),
                   "-c", str(EMBEDDER_CONTEXT),
                   "--host", "127.0.0.1", "--port", str(self._port),
                   "-t", str(self.threads),
                   "--embedding", "--pooling", "mean"]
            self._log_path, self._log_file = runner.open_server_log(
                self._port)
            # Free RAM at start: a kill frees the dead server's
            # memory, so a post-death measurement would overstate
            # what was free when it died.
            free_at_start = runner._free_ram_gb()
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    stdout=(self._log_file if self._log_file is not None
                            else subprocess.DEVNULL),
                    stderr=(subprocess.STDOUT if self._log_file is not None
                            else subprocess.DEVNULL))
            except Exception as e:
                raise EmbedderError(
                    "The embedder server could not be started (%s). "
                    "Searching by keywords only." % e)
            retry_generic = False
            deadline = time.time() + self.startup_timeout_s
            while time.time() < deadline:
                if self._proc.poll() is not None:
                    code = self._proc.poll()
                    self._proc = None
                    if self._log_file is not None:
                        try:
                            self._log_file.close()
                        except Exception:
                            pass
                    log_path = self._log_path
                    # The log file is KEPT on disk (the failure
                    # message names its path) and unregistered here,
                    # so a later close() does not delete the evidence.
                    self._log_file = None
                    self._log_path = None
                    log_text = runner.read_server_log_tail(log_path)
                    if (_attempt == 1 and not server_is_generic
                            and runner.is_chip_crash(code, log_text)):
                        # Chip-crash fallback (hardware swap): the
                        # fast runner died on an instruction this
                        # chip cannot run. Try the plain runner
                        # once. Only a chip-crash reaches here —
                        # any other exit keeps the fast failure
                        # below. The plain runner must prove it
                        # can run first; the choice is remembered
                        # for this chip.
                        generic = runner.find_generic_server()
                        if (generic is not None
                                and runner.generic_server_runs()):
                            try:
                                from tools import hardware as _hw
                                _hw.sync_cpu_dlls(BASE, "generic")
                                _fp = _hw.fingerprint(BASE)
                                _hw.note_runner_choice(
                                    BASE, _fp, "generic",
                                    "chip-crash fallback")
                            except Exception:
                                pass
                            server = generic["path"]
                            server_is_generic = True
                            retry_generic = True
                            break
                    diagnosis = runner.diagnose_server_exit(
                        code, log_text,
                        self.model_path, port=self._port,
                        log_path=log_path,
                        free_ram_gb_at_start=free_at_start)
                    raise EmbedderError(
                        "The embedder server for %s exited during "
                        "startup (exit code %s). %s Searching by "
                        "keywords only."
                        % (self.model_path.name, code, diagnosis))
                try:
                    with urllib.request.urlopen(
                            "http://127.0.0.1:%d/health" % self._port,
                            timeout=2) as resp:
                        if resp.status == 200:
                            return self
                except Exception:
                    time.sleep(0.25)
            if retry_generic:
                continue
            tail = runner.read_server_log_tail(self._log_path)
            self.close()
            msg = ("The embedder server for %s did not become ready in "
                   "time. Searching by keywords only."
                   % self.model_path.name)
            if tail.strip():
                msg += " The server's last words were:\n" + tail
            raise EmbedderError(msg)

    def __exit__(self, *exc) -> bool:
        self.close()
        return False

    def close(self) -> None:
        """Stop the server (if one was started) and release the
        llama_cpp handle. Safe to call twice or when nothing
        was started."""
        if self._llama_cpp is not None:
            try:
                self._llama_cpp.close()
            except Exception:
                pass
            self._llama_cpp = None
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        from tools import runner
        runner.close_server_log(
            {"log_file": self._log_file, "log_path": self._log_path})
        self._log_file = None
        self._log_path = None
        self._port = None

    @property
    def running(self) -> bool:
        if self._llama_cpp is not None:
            return True
        return self._proc is not None and self._proc.poll() is None

    # -- embedding ----------------------------------------------------

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts. Empty texts embed to a zero
        vector (they carry no meaning; sending them to the
        server would be an error, not an embedding). Raises
        EmbedderError on any server failure — the caller falls
        back to keywords, it never invents vectors."""
        if self._llama_cpp is not None:
            # One bad text must not kill the whole batch: it
            # gets a zero vector (keyword-retrievable, like a
            # capped row) and the rest still embed. But when
            # EVERY text fails the embedder itself is broken,
            # not one bad text — that raises, so the caller
            # falls back to keywords honestly instead of
            # reporting a batch of empty vectors as "smart".
            out: list[list[float]] = []
            failures = 0
            first_error = None
            for t in texts:
                try:
                    out.append(self._embed_one_llama_cpp(t))
                except EmbedderError as e:
                    failures += 1
                    if first_error is None:
                        first_error = e
                    out.append([0.0] * EMBEDDER_DIMS)
            if failures and failures == len(texts):
                raise first_error
            return out
        if not self.running or self._port is None:
            raise EmbedderError(
                "The embedder is not running — start it first "
                "(use it as a context manager). No vectors were "
                "made.")
        out: list[list[float]] = []
        todo: list[tuple[int, str]] = []
        for i, text in enumerate(texts):
            if not (text or "").strip():
                out.append([0.0] * EMBEDDER_DIMS)
            else:
                out.append(None)  # type: ignore[assignment]
                todo.append((i, text))
        for start in range(0, len(todo), EMBED_BATCH_SIZE):
            chunk = todo[start:start + EMBED_BATCH_SIZE]
            payload = json.dumps(
                {"input": [t for _, t in chunk]}).encode()
            req = urllib.request.Request(
                "http://127.0.0.1:%d/v1/embeddings" % self._port,
                data=payload,
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode())
            except Exception as e:
                raise EmbedderError(
                    "The embedder server did not answer (%s). "
                    "Searching by keywords only." % e)
            rows = data.get("data") or []
            if len(rows) != len(chunk):
                raise EmbedderError(
                    "The embedder server returned %d vectors for "
                    "%d texts — that does not add up, so none of "
                    "them are trusted. Searching by keywords only."
                    % (len(rows), len(chunk)))
            for (i, _), row in zip(chunk, rows):
                vec = row.get("embedding") or []
                if len(vec) != EMBEDDER_DIMS or not all(
                        isinstance(x, (int, float))
                        and math.isfinite(x) for x in vec):
                    raise EmbedderError(
                        "The embedder server returned a vector that "
                        "is not %d finite numbers. Searching by "
                        "keywords only." % EMBEDDER_DIMS)
                out[i] = [float(x) for x in vec]
        return out

    def _embed_one_llama_cpp(self, text: str) -> list[float]:
        if not (text or "").strip():
            return [0.0] * EMBEDDER_DIMS
        try:
            vec = self._llama_cpp.embed(text)
        except EmbedderError:
            raise
        except Exception as e:
            raise EmbedderError(
                "The embedder could not embed a text (%s). "
                "Searching by keywords only." % e)
        if (not isinstance(vec, (list, tuple))
                or len(vec) != EMBEDDER_DIMS
                or not all(isinstance(x, (int, float))
                           and math.isfinite(x) for x in vec)):
            # None, a wrong-length vector, or junk numbers are
            # all the same failure: the old code did len(vec)
            # first, so None escaped as a raw TypeError instead
            # of the EmbedderError every caller expects.
            raise EmbedderError(
                "The embedder returned a vector that is not %d "
                "finite numbers. Searching by keywords only."
                % EMBEDDER_DIMS)
        return [float(x) for x in vec]

    def embed(self, text: str) -> list[float]:
        """One text -> one 384-float vector."""
        return self.embed_many([text])[0]

    def __call__(self, text: str) -> list[float]:
        return self.embed(text)


def load_embedder(models_dir: str | Path | None = None,
                  **kwargs) -> VectorEmbedder:
    """Find the model file and return an unstarted embedder.
    Raises EmbedderError with a plain message when there is no
    file — the caller reports it and searches by keywords."""
    if os.environ.get("WREN_DISABLE_EMBEDDER", "").strip().lower() in (
            "1", "true", "yes"):
        raise EmbedderError(
            "Embedder disabled via WREN_DISABLE_EMBEDDER. "
            "Searching by keywords only.")
    path = find_embedder_file(models_dir)
    if path is None:
        raise EmbedderError(
            "No embedder model file found in models/. Smart search "
            "needs %s (download once, see MODEL_GUIDE.md, "
            "\"EMBEDDER\"). Searching by keywords only until it "
            "is downloaded." % EMBEDDER_FILENAME)
    return VectorEmbedder(model_path=path, **kwargs)


# ---------------------------------------------------------------------------
# Embedding cache — plain JSON, keyed by a hash of the text
# ---------------------------------------------------------------------------


def _cache_key(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text or "").lower()
    norm = " ".join(norm.split())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


class EmbeddingCache:
    """Plain-JSON cache of text -> 384-float vector, so a second
    search does not re-embed everything. The file is derived
    data: it can always be deleted and rebuilt from the stored
    rows, and it never holds a memory row itself — only vectors
    for text that is already stored. A cache written for a
    different model file or a different dimension is ignored
    (never trusted across models).

    For a SQLite-backed store (tools/memory_sqlite.py) the cache
    file is NOT used at all: the vector lives on the row itself
    (``embedding`` + ``embedding_hash`` columns), keyed by row
    id, so a deleted row's vector dies with it and a changed
    row's vector is invalidated instead of served stale. That is
    what kills the cache drift the JSON file had.
    embed_unembedded() writes to the row column for such stores;
    the JSON cache stays only for JSON-backed stores (and for
    tests)."""

    def __init__(self, path: str | Path | None = None,
                 model_name: str | None = None):
        self.path = Path(path) if path is not None else DEFAULT_CACHE_PATH
        self.model_name = model_name or EMBEDDER_FILENAME
        self.vectors: dict[str, list[float]] = {}
        self.loaded_rows = 0
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            return  # missing or corrupt cache: start empty, never crash
        if not isinstance(data, dict):
            return
        if data.get("version") != 1 or data.get("dim") != EMBEDDER_DIMS:
            return
        if data.get("model") not in (None, self.model_name,
                                     EMBEDDER_FILENAME,
                                     EMBEDDER_FILENAME_Q8):
            return  # vectors from another model are not reused
        rows = data.get("vectors") or {}
        if isinstance(rows, dict):
            for key, vec in rows.items():
                if (isinstance(vec, list) and len(vec) == EMBEDDER_DIMS
                        and all(isinstance(x, (int, float)) for x in vec)):
                    self.vectors[key] = [float(x) for x in vec]
        self.loaded_rows = len(self.vectors)

    def get(self, text: str) -> list[float] | None:
        return self.vectors.get(_cache_key(text))

    def put(self, text: str, vec: list[float]) -> None:
        if len(vec) == EMBEDDER_DIMS:
            self.vectors[_cache_key(text)] = [float(x) for x in vec]

    def __len__(self) -> int:
        return len(self.vectors)

    def save(self) -> bool:
        """Atomic save (temp file + replace). A failed save is
        reported, never fatal: the cache is rebuildable."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            payload = {"version": 1, "model": self.model_name,
                       "dim": EMBEDDER_DIMS, "vectors": self.vectors}
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            os.replace(tmp, self.path)
            return True
        except Exception:
            return False


class CachingEmbedder:
    """A callable embedder that serves cached vectors first and
    only asks the real embedder for new texts — up to the tier
    cap of new embeddings per search (see tier_caps()). Past
    the cap, an uncached text gets a zero vector: that row
    simply does not enter the vector ranking, and stays
    keyword-retrievable. The cap, the cache hits, and the
    zero-vector rows are all counted on the instance, so the
    caller can report them plainly instead of hiding them.

    Wrap one of these per search (call begin_search() first),
    or share one across a batch and read the counters after.
    """

    def __init__(self, embedder, cache: EmbeddingCache | None = None,
                 max_new: int | None = None):
        self.embedder = embedder
        self.cache = cache if cache is not None else _MemoryCache()
        self.max_new = max_new
        self.new_this_search = 0
        self.cache_hits = 0
        self.capped_rows = 0
        self.failed = False
        self.failure = ""

    def begin_search(self) -> None:
        self.new_this_search = 0
        self.cache_hits = 0
        self.capped_rows = 0

    def __call__(self, text: str) -> list[float]:
        cached = self.cache.get(text)
        if cached is not None:
            self.cache_hits += 1
            return list(cached)
        if self.max_new is not None and \
                self.new_this_search >= self.max_new:
            self.capped_rows += 1
            return [0.0] * EMBEDDER_DIMS
        try:
            vec = self.embedder(text)
            vec = list(vec)
            if not vec or not all(
                    isinstance(x, (int, float)) and math.isfinite(x)
                    for x in vec):
                # An embedder that returns None, an empty list, or
                # junk instead of raising is still a failed embed:
                # without this the vector leg would score every row
                # 0.0 and the search would be reported as a
                # successful "smart" search that matched nothing
                # by meaning.
                raise ValueError(
                    "the embedder returned no usable vector")
        except Exception as e:
            self.failed = True
            self.failure = str(e)
            raise
        self.new_this_search += 1
        try:
            self.cache.put(text, vec)
        except Exception:
            pass
        return list(vec)


class _MemoryCache:
    """In-memory stand-in for EmbeddingCache (no file). Used
    when the caller wants caching within one search but no
    file on disk — for example a test, or a search the owner
    did not ask to persist."""

    def __init__(self):
        self.vectors: dict[str, list[float]] = {}

    def get(self, text: str) -> list[float] | None:
        vec = self.vectors.get(_cache_key(text))
        return list(vec) if vec is not None else None

    def put(self, text: str, vec: list[float]) -> None:
        if len(vec) == EMBEDDER_DIMS:
            self.vectors[_cache_key(text)] = [float(x) for x in vec]

    def save(self) -> bool:
        return True

    def __len__(self) -> int:
        return len(self.vectors)


# ---------------------------------------------------------------------------
# Smart retrieval — the wiring point for the CLI and the GUI
# ---------------------------------------------------------------------------


def smart_retrieve(store: dict, query: str, top_k: int = 5,
                   embedder=None, cache=None,
                   tier: str | None = None,
                   threshold: float | None = None,
                   reranker=None, graph_leg: bool = True,
                   people: dict | None = None) -> dict:
    """Search live memory, smart when an embedder is given,
    keyword-only otherwise. Returns a dict — never raises for
    a missing or broken embedder:

      {"hits": [...],            # same shape as fm.retrieve()
       "method": "smart" | "keyword-only",
       "status": "...",          # plain language, safe to show
       "tier": "small"|"standard"|"large",
       "cap_new": int,           # new embeddings allowed this search
       "embedded_new": int, "cache_hits": int, "capped_rows": int}

    The keyword path is byte-for-byte the existing behaviour:
    with embedder=None this calls fm.retrieve() with no
    embedder and nothing else changes. With an embedder, the
    same fm.retrieve() runs with a caching callable, so the
    fusion (RRF + MMR + no-age score) is shared, not copied.
    ``reranker`` (a callable, tools/reranker.py) is passed
    straight through to fm.retrieve(): it re-reads the
    shortlist after MMR and reorders it — it never gates, and
    a failing re-ranker leaves the fused order exactly as it
    was. ``graph_leg`` (Stage 2 S7, always on since Bunny
    removed the memory switches, Nov 11 ~23:55 CST) is passed
    straight through the same way: Personalized PageRank as a
    third RRF list, plus the person scope.
    """
    from tools import forever_memory as fm

    tier = tier or machine_tier()
    cap_new, _batch_cap = tier_caps(tier)
    if threshold is None:
        threshold = fm.ABSTAIN_THRESHOLD
    if embedder is None:
        hits = fm.retrieve(store, query, top_k=top_k,
                           threshold=threshold, reranker=reranker,
                           graph_leg=graph_leg, people=people)
        return {"hits": hits, "method": "keyword-only",
                "status": ("Keyword-only search — no embedder "
                           "loaded, so meaning was matched by words, "
                           "not by what they mean. Download the "
                           "embedder model once (MODEL_GUIDE.md, "
                           "\"EMBEDDER\") for smart search."),
                "tier": tier, "cap_new": cap_new,
                "embedded_new": 0, "cache_hits": 0, "capped_rows": 0}
    if cache is None or getattr(store, "db_path", None):
        # A SQLite-backed store keeps its vectors on the rows —
        # the JSON cache file is not written for it (the in-memory
        # cache still saves re-embedding within this one search).
        cache = _MemoryCache()
    wrapper = CachingEmbedder(embedder, cache=cache, max_new=cap_new)
    wrapper.begin_search()
    hits = fm.retrieve(store, query, top_k=top_k, embedder=wrapper,
                       threshold=threshold, reranker=reranker,
                       graph_leg=graph_leg, people=people)
    if wrapper.failed:
        return {"hits": hits, "method": "keyword-only",
                "status": ("Smart search could not run (%s) — "
                           "searched by keywords only instead, "
                           "nothing was lost."
                           % (wrapper.failure or "embedder failed")),
                "tier": tier, "cap_new": cap_new,
                "embedded_new": wrapper.new_this_search,
                "cache_hits": wrapper.cache_hits,
                "capped_rows": wrapper.capped_rows}
    status = ("Smart search — meaning matched as well as words "
              "(%d new embeddings, %d from cache"
              % (wrapper.new_this_search, wrapper.cache_hits))
    if wrapper.capped_rows:
        status += (", %d rows not embedded yet on this tier — "
                   "they were still searchable by keywords"
                   % wrapper.capped_rows)
    status += ")."
    try:
        cache.save()
    except Exception:
        pass
    return {"hits": hits, "method": "smart", "status": status,
            "tier": tier, "cap_new": cap_new,
            "embedded_new": wrapper.new_this_search,
            "cache_hits": wrapper.cache_hits,
            "capped_rows": wrapper.capped_rows}


def talk_recall(store: dict, query: str, top_k: int = 5,
                people: dict | None = None,
                cache: EmbeddingCache | None = None) -> list[dict]:
    """Retrieval for a talk turn (CLI main.py cmd_talk, GUI
    gui/chat.py chat_turn): the vector leg, wired in.

    With the embedder running this is smart_retrieve() — the
    question embedded, live rows cosine-ranked, fused with the
    keyword + graph legs by the same RRF + MMR + no-age score
    the SQLite-backed stores already use — so a fact worded one
    way is found by a question worded another way, with no
    shared keyword. Without an embedder (no model file, no
    server, a failed load) this is plain fm.retrieve(): the
    keyword + graph behaviour the talk path has always had,
    byte for byte — a broken embedder costs a reply its vector
    leg, never the reply, and never a stored row.

    The vector leg only ADDS a ranking to the fusion; it never
    gates. The abstention gate still reads the best fused
    score, which the relevance normalisation keeps at or above
    0.45 whenever any candidate exists — so the leg cannot make
    retrieval abstain more (the NS PC hybrid abstention was a
    gate on vector scores; there is no such gate here).

    ``cache`` is the persistent vector cache (a JSON file of
    text -> vector, derived data, rebuildable). When None the
    default file (self/vector_cache.json) is used, so rows stay
    embedded across turns and a later turn re-embeds nothing
    it already embedded. Tests and one-off checks pass their
    own cache (usually in a temp dir) so the live file is never
    touched by a test. The talk path deliberately does NOT
    rerank (tools/forever_memory.py, retrieve() docstring) — so
    there is no reranker parameter: the fused order is the
    reply's order.
    """
    from tools import forever_memory as fm

    if cache is None:
        # The cache lives next to the store it belongs to: a
        # store loaded from a temp dir (tests, preserved check
        # copies) keeps its vectors there, never in the live
        # tree. A store with no known file falls back to the
        # default file, exactly as before.
        json_path = getattr(store, "json_path", None)
        if json_path:
            cache = EmbeddingCache(
                Path(json_path).with_name("vector_cache.json"))
        else:
            cache = EmbeddingCache()
    try:
        with load_embedder() as emb:
            result = smart_retrieve(store, query, top_k=top_k,
                                    embedder=emb, cache=cache,
                                    graph_leg=True, people=people)
        return result["hits"]
    except EmbedderError:
        pass
    return fm.retrieve(store, query, top_k=top_k,
                       graph_leg=True, people=people)


def embed_unembedded(store: dict, embedder, cache=None,
                     tier: str | None = None) -> dict:
    """Batch-embed every live row that has no vector yet, up to
    the tier's batch cap. This is the downtime / manual job: run
    it once and later searches cost almost nothing. Returns
    counts; never raises for a broken embedder — the failure is
    reported in the dict and the store is untouched. Rows are
    embedded in importance order, so the rows most likely to
    matter are embedded first on a small machine.

    What is embedded is the row's PREFIX + text (the contextual
    text retrieval uses), so a cached vector always matches what
    a search asks for. For a SQLite-backed store the vectors are
    written to the row column itself (``stored_in`` is "sqlite"
    and the JSON cache is not touched); for a JSON-backed store
    they go to the cache file as before (``stored_in`` "cache").
    """
    from tools import forever_memory as fm
    from tools import memory_prefix as _prefix_mod

    tier = tier or machine_tier()
    _per_search, batch_cap = tier_caps(tier)
    rows = sorted(fm.live_rows(store),
                  key=lambda r: (-r.get("importance", 0), r["id"]))
    db_path = getattr(store, "db_path", None)
    if db_path:
        # SQLite mode: the row column is the cache. A row counts
        # as embedded only while its stored vector matches the
        # exact prefix + text it was made from.
        try:
            from tools import memory_sqlite as msql

            stored = msql.load_stored_vectors(
                db_path, [r["id"] for r in rows])
        except Exception:
            stored = {}
            msql = None

        def _has_valid(row):
            if msql is None:
                return False
            got = stored.get(row["id"])
            if got is None:
                return False
            _vec, ehash = got
            prefix = row.get("prefix") or _prefix_mod.render_prefix(row)
            return ehash == msql.embedding_text_hash(prefix,
                                                     row["text"])

        missing = [r for r in rows if not _has_valid(r)]
        todo = missing[:batch_cap]
        embedded = 0
        try:
            for start in range(0, len(todo), EMBED_BATCH_SIZE):
                chunk = todo[start:start + EMBED_BATCH_SIZE]
                texts = [_prefix_mod.prefixed_text(r) for r in chunk]
                vecs = embedder.embed_many(texts) \
                    if hasattr(embedder, "embed_many") \
                    else [embedder(t) for t in texts]
                for row, vec in zip(chunk, vecs):
                    prefix = row.get("prefix") or \
                        _prefix_mod.render_prefix(row)
                    if msql.store_embedding(db_path, row["id"], vec,
                                            prefix, row["text"]):
                        embedded += 1
        except Exception as e:
            return {"embedded": embedded,
                    "already_cached": len(rows) - len(missing),
                    "total_live": len(rows),
                    "remaining_unembedded": len(missing) - embedded,
                    "tier": tier, "batch_cap": batch_cap,
                    "stored_in": "sqlite", "ok": False,
                    "status": ("Batch embedding stopped early (%s) — "
                               "%d rows embedded on their rows, the "
                               "rest are still searchable by keywords."
                               % (e, embedded))}
        return {"embedded": embedded,
                "already_cached": len(rows) - len(missing),
                "total_live": len(rows),
                "remaining_unembedded": len(missing) - embedded,
                "tier": tier, "batch_cap": batch_cap,
                "stored_in": "sqlite", "ok": True,
                "status": ("Embedded %d rows on their rows (%d were "
                           "already embedded, %d still unembedded on "
                           "this tier)."
                           % (embedded, len(rows) - len(missing),
                              len(missing) - embedded))}
    if cache is None:
        cache = _MemoryCache()
    missing = [r for r in rows
               if cache.get(_prefix_mod.prefixed_text(r)) is None]
    todo = missing[:batch_cap]
    embedded = 0
    try:
        for start in range(0, len(todo), EMBED_BATCH_SIZE):
            chunk = todo[start:start + EMBED_BATCH_SIZE]
            vecs = embedder.embed_many(
                [_prefix_mod.prefixed_text(r) for r in chunk]) \
                if hasattr(embedder, "embed_many") \
                else [embedder(_prefix_mod.prefixed_text(r))
                      for r in chunk]
            for row, vec in zip(chunk, vecs):
                cache.put(_prefix_mod.prefixed_text(row), vec)
                embedded += 1
    except Exception as e:
        return {"embedded": embedded,
                "already_cached": len(rows) - len(missing),
                "total_live": len(rows),
                "remaining_unembedded": len(missing) - embedded,
                "tier": tier, "batch_cap": batch_cap,
                "stored_in": "cache", "ok": False,
                "status": ("Batch embedding stopped early (%s) — "
                           "%d rows embedded, the rest are still "
                           "searchable by keywords."
                           % (e, embedded))}
    try:
        cache.save()
    except Exception:
        pass
    return {"embedded": embedded,
            "already_cached": len(rows) - len(missing),
            "total_live": len(rows),
            "remaining_unembedded": len(missing) - embedded,
            "tier": tier, "batch_cap": batch_cap,
            "stored_in": "cache", "ok": True,
            "status": ("Embedded %d rows (%d were already cached, "
                       "%d still unembedded on this tier)."
                       % (embedded, len(rows) - len(missing),
                          len(missing) - embedded))}


def status(models_dir: str | Path | None = None,
           cache: EmbeddingCache | None = None) -> dict:
    """Plain-language embedder status for the CLI, the GUI, and
    diagnostics. Every field comes from the real disk, never
    from a guess. ``present`` is False until the file is there
    AND reads as a GGUF."""
    path = find_embedder_file(models_dir)
    server = _find_server_binary()
    info: dict = {
        "present": False,
        "file": None,
        "model": EMBEDDER_FILENAME,
        "repo": EMBEDDER_REPO,
        "dims": EMBEDDER_DIMS,
        "server_found": bool(server),
        "cached_vectors": len(cache.vectors) if cache is not None else 0,
        "sha256_matches": None,
    }
    if path is None:
        info["status"] = (
            "No embedder model downloaded — smart search is off "
            "and memory is searched by keywords only. Download "
            "once: %s" % EMBEDDER_DOWNLOAD_HINT)
        return info
    info["file"] = str(path)
    if not _is_gguf(path):
        info["status"] = (
            "Embedder file %s is present but does not look like a "
            "GGUF file — it may be corrupt or an interrupted "
            "download. Delete it and download it again; memory "
            "is searched by keywords only until then."
            % path.name)
        return info
    digest = _sha256(path)
    info["sha256_matches"] = (digest == EMBEDDER_SHA256
                              if digest else None)
    info["present"] = True
    extra = ""
    if info["sha256_matches"] is False:
        extra = (" (the file's checksum differs from the one this "
                 "build was tested against — it still loads if it "
                 "embeds, but re-downloading is safer)")
    if not server:
        extra += (" (no llama-server binary was found, so the "
                  "embedder cannot run yet)")
    info["status"] = (
        "Embedder ready: %s, %d-dim, %s%s. Smart search can run."
        % (path.name, EMBEDDER_DIMS,
           "checksum matches the tested file"
           if info["sha256_matches"] else
           "checksum not checked" if info["sha256_matches"] is None
           else "checksum differs",
           extra))
    return info
