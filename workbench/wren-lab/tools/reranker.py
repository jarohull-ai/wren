"""MiniLM cross-encoder re-ranker for Wren PC (Stage 1, automation
design pass §2 "Memory, storage move"; research note #17).

The two search legs are fast but shallow: BM25 counts shared
words, the embedder compares one vector per row. Neither one
actually *reads* the question next to the memory. A cross-encoder
does: it takes the question and one memory row together, reads
them as a pair, and scores how well the row answers the question.
It cannot precompute anything — scoring 20 candidates means 20
forward passes at query time — so it only ever runs on a
shortlist, never on the whole store. Cheap search finds the
candidates, the careful reader orders them.

The model is cross-encoder/ms-marco-MiniLM-L-6-v2 (Apache 2.0,
the Stage 1 model in the research: the one that fits everywhere),
as a community GGUF conversion, run through the pinned
``bin/llama-server`` binary with ``--reranking --pooling rank``
on 127.0.0.1 only — the same binary and the same load-for-one-
job discipline as the embedder (tools/vector_search.py). It is
never resident alongside the chat brain, and it is never a
load-at-startup dependency: no model file, no server, no crash —
retrieval falls back to the fused order and says so plainly.

The model file is NOT bundled and NOT in the zip. It is
downloaded once by the owner (see MODEL_GUIDE.md, "RERANKER")
into ``models/``. For development and tests it may sit in the
tree's ``models/``; packaging never ships ``models/``.

Rules (research note #17, §2.5 — kept as code, not prose):
  1. The re-ranker REORDERS, it does not gate. The abstention
     gate keeps using the fused RRF score (tools/forever_memory
     .retrieve), because that gate is calibrated on our own
     labelled set and the re-ranker's score scale is different
     for every model. A row the re-ranker dislikes still
     returns, just lower.
  2. The re-ranker only ever sees the fused shortlist (top-20),
     never the store.
  3. Fallback is total and silent: model missing, load failure,
     timeout, or any error -> the reply proceeds on the fused
     order and nothing else changes. A re-ranker must never be
     a reason a question goes unanswered.
  4. Scores are never compared across models. If the model
     changes, the calibration changes.

Honest limit, stated plainly (research note #17, §2.2): the
published reranking wins are on document RAG (passages, tens
of thousands of queries). Our rows are one or two sentences,
and the candidate pool is small — on rows like ours the gain
may be smaller, and one independent evaluation found forced
re-ranking can even regress. The re-ranker used to ship
behind a switch (memory_rerank, default OFF); Bunny removed
it (Nov 11 ~23:55 CST: memory stuff always works, no
switches), so re-ranking now always runs when the model file
is there. "It does not help on our rows" is still a
legitimate outcome that removes the re-ranker, not a failure.

Stdlib only. No network beyond 127.0.0.1, no model download
here, no personal names, genderless language throughout.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
MODELS_DIR = BASE / "models"
SELF_DIR = BASE / "self"

RERANKER_FILENAME = "ms-marco-MiniLM-L6-v2-Q8_0.gguf"
RERANKER_REPO = "toolittlecakes/ms-marco-MiniLM-L6-v2-Q8_0-GGUF"
RERANKER_SOURCE_FILE = "ms-marco-minilm-l6-v2-q8_0.gguf"
RERANKER_SOURCE_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
RERANKER_LICENSE = "Apache 2.0"
# sha256 of the Q8_0 file as downloaded for development/testing
# (2026-11-11, 25,281,216 bytes). A download that does not match
# this hash is not the file this module was tested against — say
# so, do not silently trust it. The hash is checked only by
# status(); loading never refuses a file on hash alone, because
# the publisher may re-quantise; the GGUF magic + a live rank
# are the load-time checks.
RERANKER_SHA256 = (
    "abd9981017b211e954965fd57e5e80fd8c046277c2a5d20f8e302d4082bbf7b7"
)
RERANKER_DOWNLOAD_HINT = (
    "curl -L -o models/%s "
    "https://huggingface.co/%s/resolve/main/%s"
    % (RERANKER_FILENAME, RERANKER_REPO, RERANKER_SOURCE_FILE)
)

# Top-N candidates the re-ranker ever re-reads (Stage 1: top-20
# on PC). More than that costs time for no measured gain on
# one-sentence rows.
RERANK_TOP_N = 20
# A rank call that takes longer than this is treated as a failed
# re-ranker: the reply proceeds on the fused order. (Research
# proposal was >2 s on PC; 5 s is the shipped bound — comfortably
# above the measured sub-second cost for 20 short pairs, still
# bounded so a stalled server cannot hang a reply. Re-measure
# on the T430; the suite, not this number, decides whether the
# re-ranker stays.)
RANK_TIMEOUT_S = 5.0


class RerankerError(Exception):
    """The re-ranker could not be loaded or could not run. Plain
    language, safe to show: it never carries a stored memory."""


def find_reranker_file(models_dir: str | Path | None = None) -> Path | None:
    """The re-ranker GGUF on disk, or None. Order: the
    WREN_RERANKER_MODEL env var (an explicit file path, for
    tests and for a model kept outside models/), then the Q8_0
    file in models/. Never downloads anything, never guesses a
    filename."""
    env = os.environ.get("WREN_RERANKER_MODEL", "").strip()
    if env:
        candidate = Path(env).expanduser()
        if candidate.is_file():
            return candidate
    base = Path(models_dir) if models_dir is not None else MODELS_DIR
    candidate = base / RERANKER_FILENAME
    if candidate.is_file():
        return candidate
    return None


def _is_gguf(path: Path) -> bool:
    """Cheap corrupt-file check before any server is started:
    the GGUF magic bytes plus a plausible size."""
    try:
        if path.stat().st_size < 1024 * 1024:
            return False
        with open(path, "rb") as fh:
            return fh.read(4) == b"GGUF"
    except Exception:
        return False


def _sha256(path: Path) -> str | None:
    try:
        import hashlib

        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except Exception:
        return None


def _find_server_binary() -> str | None:
    """The llama-server binary, reusing the runner's own lookup
    so this module never invents a second search order."""
    try:
        from tools import runner

        found = runner.find_server()
        if found:
            return found["path"]
    except Exception:
        pass
    import shutil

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


class Reranker:
    """A MiniLM cross-encoder re-ranker, served by llama-server
    in reranking mode. Use as a context manager — the server is
    started on entry and stopped on exit, so it is never left
    running and never sits resident next to the chat brain.

    The instance is callable: ``reranker(query, docs)`` returns
    one relevance score per document, in the documents' order,
    so it plugs straight into ``forever_memory.retrieve(...,
    reranker=...)``.
    """

    def __init__(self, model_path: str | Path | None = None,
                 models_dir: str | Path | None = None,
                 server_binary: str | None = None,
                 threads: int | None = None,
                 startup_timeout_s: float = 120.0,
                 rank_timeout_s: float = RANK_TIMEOUT_S):
        if model_path is None:
            model_path = find_reranker_file(models_dir)
        if model_path is None:
            raise RerankerError(
                "No re-ranker model file found in models/. "
                "Re-ranking needs %s (download once, see "
                "MODEL_GUIDE.md, \"RERANKER\"). Searching in fused "
                "order until it is downloaded." % RERANKER_FILENAME)
        self.model_path = Path(model_path)
        self.server_binary = server_binary
        self.threads = threads if threads is not None else min(
            os.cpu_count() or 4, 4)
        self.startup_timeout_s = startup_timeout_s
        self.rank_timeout_s = rank_timeout_s
        self._proc: subprocess.Popen | None = None
        self._port: int | None = None
        self._log_path: str | None = None
        self._log_file = None  # the server's own log file, when open

    # -- lifecycle ----------------------------------------------------

    def __enter__(self) -> "Reranker":
        if not self.model_path.is_file():
            raise RerankerError(
                "Re-ranker model file is missing: %s. Searching in "
                "fused order." % self.model_path)
        if not _is_gguf(self.model_path):
            raise RerankerError(
                "Re-ranker model file %s does not look like a GGUF "
                "file (wrong magic bytes or too small) — it may be "
                "corrupt or an interrupted download. Delete it and "
                "download it again; searching in fused order until "
                "then." % self.model_path.name)
        server = self.server_binary or _find_server_binary()
        if not server:
            raise RerankerError(
                "No llama-server binary found (bin/llama-server), "
                "so the re-ranker cannot run. Searching in fused "
                "order.")
        from tools import runner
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
                   "-c", "512",
                   "--host", "127.0.0.1", "--port", str(self._port),
                   "-t", str(self.threads),
                   "--reranking", "--pooling", "rank"]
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
                raise RerankerError(
                    "The re-ranker server could not be started (%s). "
                    "Searching in fused order." % e)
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
                    raise RerankerError(
                        "The re-ranker server for %s exited during "
                        "startup (exit code %s). %s Searching in fused "
                        "order."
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
            msg = ("The re-ranker server for %s did not become ready in "
                   "time. Searching in fused order."
                   % self.model_path.name)
            if tail.strip():
                msg += " The server's last words were:\n" + tail
            raise RerankerError(msg)

    def __exit__(self, *exc) -> bool:
        self.close()
        return False

    def close(self) -> None:
        """Stop the server (if one was started). Safe to call
        twice or when nothing was started."""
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
        return self._proc is not None and self._proc.poll() is None

    # -- ranking ------------------------------------------------------

    def rank(self, query: str, docs: list[str]) -> list[float]:
        """One relevance score per document, in the documents'
        order. Higher means the document answers the query
        better. Raises RerankerError on any server failure —
        the caller falls back to the fused order, it never
        invents scores."""
        if not self.running or self._port is None:
            raise RerankerError(
                "The re-ranker is not running — start it first "
                "(use it as a context manager). No scores were "
                "made.")
        docs = [str(d or "") for d in (docs or [])]
        if not docs:
            return []
        payload = json.dumps(
            {"query": query or "", "documents": docs}).encode()
        req = urllib.request.Request(
            "http://127.0.0.1:%d/rerank" % self._port,
            data=payload,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(
                    req, timeout=self.rank_timeout_s) as resp:
                data = json.loads(resp.read().decode())
        except Exception as e:
            raise RerankerError(
                "The re-ranker server did not answer (%s). "
                "Searching in fused order." % e)
        results = data.get("results") or []
        scores: dict[int, float] = {}
        for item in results:
            try:
                idx = int(item.get("index"))
                score = float(item.get("relevance_score"))
            except (TypeError, ValueError):
                continue
            scores[idx] = score
        if len(scores) != len(docs):
            raise RerankerError(
                "The re-ranker server returned %d scores for %d "
                "documents — that does not add up, so none of them "
                "are trusted. Searching in fused order."
                % (len(scores), len(docs)))
        return [scores[i] for i in range(len(docs))]

    def __call__(self, query: str, docs: list[str]) -> list[float]:
        return self.rank(query, docs)


def load_reranker(models_dir: str | Path | None = None,
                  **kwargs) -> Reranker:
    """Find the model file and return an unstarted re-ranker.
    Raises RerankerError with a plain message when there is no
    file — the caller reports it and searches in fused order."""
    path = find_reranker_file(models_dir)
    if path is None:
        raise RerankerError(
            "No re-ranker model file found in models/. Re-ranking "
            "needs %s (download once, see MODEL_GUIDE.md, "
            "\"RERANKER\"). Searching in fused order until it is "
            "downloaded." % RERANKER_FILENAME)
    return Reranker(model_path=path, **kwargs)


def rerank_enabled(switches_path=None) -> bool:
    """Always True. The memory_rerank switch is gone (Bunny,
    Nov 11 ~23:55 CST: memory stuff always works, no
    switches) — re-ranking runs whenever the model file is
    there. ``switches_path`` is accepted for compatibility
    and ignored."""
    return True


def status(models_dir: str | Path | None = None,
           switches_path=None) -> dict:
    """Plain-language re-ranker status for the CLI, the GUI, and
    diagnostics. Every field comes from the real disk, never
    from a guess. ``present`` is False until the file is there
    AND reads as a GGUF."""
    path = find_reranker_file(models_dir)
    server = _find_server_binary()
    info: dict = {
        "present": False,
        "file": None,
        "model": RERANKER_SOURCE_MODEL,
        "repo": RERANKER_REPO,
        "license": RERANKER_LICENSE,
        "server_found": bool(server),
        "switch_on": rerank_enabled(switches_path),
        "sha256_matches": None,
    }
    if path is None:
        info["status"] = (
            "No re-ranker model downloaded — memory search runs "
            "in fused order (keyword + meaning, no re-read). "
            "Download once: %s" % RERANKER_DOWNLOAD_HINT)
        return info
    info["file"] = str(path)
    if not _is_gguf(path):
        info["status"] = (
            "Re-ranker file %s is present but does not look like "
            "a GGUF file — it may be corrupt or an interrupted "
            "download. Delete it and download it again; memory "
            "search runs in fused order until then." % path.name)
        return info
    digest = _sha256(path)
    if RERANKER_SHA256:
        info["sha256_matches"] = (digest == RERANKER_SHA256
                                  if digest else None)
    info["present"] = True
    extra = ""
    if info["sha256_matches"] is False:
        extra = (" (the file's checksum differs from the one this "
                 "build was tested against — it still ranks if it "
                 "loads, but re-downloading is safer)")
    if not server:
        extra += (" (no llama-server binary was found, so the "
                  "re-ranker cannot run yet)")
    info["status"] = (
        "Re-ranker ready: %s, %s%s. Re-ranking always runs — "
        "there is no switch for it."
        % (path.name, RERANKER_SOURCE_MODEL, extra))
    return info


__all__ = ["Reranker", "RerankerError", "load_reranker",
           "find_reranker_file", "rerank_enabled", "status",
           "RERANKER_FILENAME", "RERANK_TOP_N", "RANK_TIMEOUT_S"]
