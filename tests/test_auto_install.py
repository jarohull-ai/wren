"""Tests for the brain install (tools/auto_install.py,
tools/fetch_model.py, and the install.py ask-first gates).

Everything is mocked — a fake llama.cpp ZIP, a fake model file,
fake winget, fake subprocess — no network, no real downloads.
The real installer behaviour (never raises, plain words, a
half-file is never a model) is what is pinned here.

Ask-first (Bunny, Nov 13 ~03:37): the runner and the starter
model only download if the owner says yes — a no downloads
nothing. The two small MiniLM memory models are the exception:
they are part of the install, always, no asking (Bunny,
Nov 13 ~03:38).
"""

import io
import json
import os
import stat
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import auto_install as automod
from tools import fetch_model as fetchmod


# ----------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------

class FakeResponse:
    """A stand-in for a urllib response: read(n), status, headers."""

    def __init__(self, data=b"", status=200, headers=None, url=""):
        self._data = data
        self._pos = 0
        self.status = status
        self.headers = headers or {}
        self._url = url

    def read(self, n=-1):
        if n is None or n < 0:
            out = self._data[self._pos:]
            self._pos = len(self._data)
            return out
        out = self._data[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def geturl(self):
        """The final URL after redirects (for the /latest tag
        fallback)."""
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _url_of(req):
    if isinstance(req, str):
        return req
    return req.full_url


class FakeOpener:
    """Serves canned responses. Records every request (for Range
    assertions) and every timeout it was called with. ``routes``
    maps a substring of the URL to a callable(request) ->
    FakeResponse."""

    def __init__(self, routes):
        self.routes = routes
        self.requests = []
        self.timeouts = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        self.timeouts.append(timeout)
        url = _url_of(req)
        for needle, fn in self.routes:
            if needle in url:
                return fn(req)
        raise AssertionError("unexpected URL: %s" % url)


def _model_routes(content, support_range=True):
    """A fake Hugging Face file: honours Range when asked."""

    def serve(req):
        range_hdr = None
        if hasattr(req, "get_header"):
            range_hdr = req.get_header("Range")
        if support_range and range_hdr:
            try:
                start = int(range_hdr.split("=")[1].split("-")[0])
            except Exception:
                start = 0
            return FakeResponse(content[start:], status=206)
        return FakeResponse(content, status=200)

    return [("huggingface.co", serve)]


def _releases_routes(zip_bytes, zip_size=None, releases=None):
    """A fake GitHub releases list: first release without a CPU
    ZIP unless ``releases`` says otherwise, then the PINNED
    release (V32: the installer only installs the pinned
    nightly tag) with it."""

    if releases is None:
        import hashlib as _hashlib
        pin = automod.PINNED_WINDOWS_NIGHTLY_TAG
        releases = [
            {"tag_name": "b9999",
             "assets": [{"name": "llama-b9999-bin-win-cuda-12.4-x64.zip",
                         "browser_download_url": "https://example.invalid/cuda.zip",
                         "size": 123}]},
            {"tag_name": pin,
             "assets": [{"name": "llama-%s-bin-win-cpu-x64.zip" % pin,
                         "browser_download_url": "https://example.invalid/cpu.zip",
                         # V32: the download is hash-verified when
                         # the release API publishes a digest — and
                         # an unverified download with no model to
                         # test it with does not count as installed.
                         "digest": "sha256:" + _hashlib.sha256(
                             zip_bytes).hexdigest(),
                         "size": zip_size if zip_size is not None else len(zip_bytes)}]},
        ]

    def serve_releases(req):
        return FakeResponse(json.dumps(releases).encode(), status=200)

    def serve_zip(req):
        return FakeResponse(zip_bytes, status=200)

    return [("api.github.com", serve_releases),
            ("example.invalid/cpu.zip", serve_zip),
            ("example.invalid/cuda.zip",
             lambda req: FakeResponse(b"not a zip", status=200))]


def _make_zip(members):
    """members: {name: bytes} -> real ZIP bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _make_executable(path, data=b"MZ fake binary"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.chmod(path, 0o755)
    return path


# ----------------------------------------------------------------
# Runner: already present, and all-paths-fail
# ----------------------------------------------------------------

def test_runner_already_present_is_revalidated(tmp_path, monkeypatch):
    # V32: "already there" is no longer trusted blindly — the
    # runner is smoke-tested (--version) before it is kept, so
    # a binary carried over from an older version that cannot
    # run is not kept. The fake binary is not real code, so the
    # run is faked too.
    _make_executable(tmp_path / "bin" / "llama.exe")
    calls = []
    ok, msg = automod.install_runner(
        tmp_path,
        run=lambda *a, **k: calls.append(a) or SimpleNamespace(returncode=0),
        opener=lambda req: calls.append(req) or (_ for _ in ()).throw(
            AssertionError("network used")),
    )
    assert ok is True
    assert "already there" in msg
    # The smoke test ran (--version), and nothing else: no
    # download, no second install.
    assert calls, "the already-installed runner was never checked"
    assert all(c[0][1] == "--version" for c in calls)


def test_runner_all_paths_fail_is_a_plain_message(tmp_path, monkeypatch):
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)

    def boom(req):
        raise ConnectionError("no internet")

    ok, msg = automod.install_runner(tmp_path, opener=boom, is_windows=True)
    assert ok is False
    assert "by hand" in msg
    assert "winget install llama.cpp" in msg
    assert not (tmp_path / "bin").exists()


def test_runner_candidates_windows_exe_first(tmp_path):
    # V40.1 (Nov 24, 2026): on Windows the .exe names come
    # first — a Linux binary in a Windows tree must never be
    # picked ahead of the real Windows one (the tester hit
    # exactly that: the dependency check picked the ELF while
    # the brain loaded on the .exe).
    cands = automod.runner_candidates(tmp_path, is_windows=True)
    exe = cands.index(str(tmp_path / "bin" / "llama-server.exe"))
    bare = cands.index(str(tmp_path / "bin" / "llama-server"))
    assert exe < bare
    assert cands[-2:] == ["llama-server", "llama"]


def test_runner_candidates_linux_bare_first(tmp_path):
    # The mirror: on Linux the bare names come first.
    cands = automod.runner_candidates(tmp_path, is_windows=False)
    bare = cands.index(str(tmp_path / "bin" / "llama-server"))
    exe = cands.index(str(tmp_path / "bin" / "llama-server.exe"))
    assert bare < exe


def test_runner_candidates_generic_first_without_avx512(tmp_path, monkeypatch):
    # AVX2-only CPUs SIGILL on the optimized build: generic first.
    monkeypatch.setattr(automod, "_cpu_lacks_avx512", lambda: True)
    cands = automod.runner_candidates(tmp_path, is_windows=False)
    generic = cands.index(str(tmp_path / "bin" / "llama-server-generic"))
    bare = cands.index(str(tmp_path / "bin" / "llama-server"))
    assert generic < bare


def test_find_runner_windows_skips_linux_elf(tmp_path, monkeypatch):
    # V40.1: on Windows the Linux ELF in bin/ is not a runner
    # (os.access(X_OK) says yes for any existing file on
    # Windows — the tester hit exactly that). The .exe wins
    # when both are there, and the ELF alone is not a runner
    # at all.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "llama-server").write_bytes(b"\x7fELF fake linux")
    (bin_dir / "llama-server.exe").write_bytes(b"MZ fake windows")
    assert automod.find_runner(tmp_path, is_windows=True) == str(
        bin_dir / "llama-server.exe")
    (bin_dir / "llama-server.exe").unlink()
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    assert automod.find_runner(tmp_path, is_windows=True) is None


# ----------------------------------------------------------------
# Runner: Windows release ZIP
# ----------------------------------------------------------------

def test_windows_zip_install(tmp_path, monkeypatch):
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    zip_bytes = _make_zip({"llama.exe": b"MZ fake llama",
                           "README.md": b"docs"})
    opener = FakeOpener(_releases_routes(zip_bytes))
    # The smoke test (--version) runs the installed binary: the
    # fake binary is not real code, so the run is faked too.
    ok, msg = automod.install_runner(
        tmp_path, opener=opener, is_windows=True,
        run=lambda cmd, **k: SimpleNamespace(returncode=0,
                                             stderr=b""))
    assert ok is True, msg
    dest = tmp_path / "bin" / "llama.exe"
    assert dest.exists()
    assert dest.read_bytes() == b"MZ fake llama"
    # The first release (a newer, unpinned nightly with no CPU
    # asset) was skipped for the pinned one.
    assert any("api.github.com" in _url_of(r) for r in opener.requests)


def test_windows_zip_prefers_llama_server_exe(tmp_path, monkeypatch):
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    zip_bytes = _make_zip({"llama-server.exe": b"MZ old server",
                           "llama.exe": b"MZ new llama"})
    opener = FakeOpener(_releases_routes(zip_bytes))
    ok, msg = automod.install_runner(
        tmp_path, opener=opener, is_windows=True,
        run=lambda cmd, **k: SimpleNamespace(returncode=0,
                                             stderr=b""))
    assert ok is True, msg
    assert (tmp_path / "bin" / "llama-server.exe").exists()
    assert not (tmp_path / "bin" / "llama.exe").exists()


def test_windows_zip_wrong_size_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    zip_bytes = _make_zip({"llama.exe": b"MZ fake llama"})
    opener = FakeOpener(_releases_routes(zip_bytes, zip_size=len(zip_bytes) + 10))
    ok, msg = automod.install_runner(tmp_path, opener=opener, is_windows=True)
    assert ok is False
    assert "wrong size" in msg
    assert not (tmp_path / "bin" / "llama.exe").exists()


def test_windows_zip_extracts_only_the_binary(tmp_path, monkeypatch):
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    zip_bytes = _make_zip({
        "llama.exe": b"MZ fake llama",
        "notes.txt": b"do not install me",
        "../evil.exe": b"must never escape the zip",
        "sub/llama.exe": b"nested copy must not win",
    })
    opener = FakeOpener(_releases_routes(zip_bytes))
    ok, msg = automod.install_runner(
        tmp_path, opener=opener, is_windows=True,
        run=lambda cmd, **k: SimpleNamespace(returncode=0,
                                             stderr=b""))
    assert ok is True, msg
    assert (tmp_path / "bin" / "llama.exe").read_bytes() == b"MZ fake llama"
    assert not (tmp_path / "evil.exe").exists()
    assert not (tmp_path.parent / "evil.exe").exists()
    assert not (tmp_path / "bin" / "notes.txt").exists()


def test_windows_zip_no_cpu_asset_anywhere(tmp_path, monkeypatch):
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    releases = [{"tag_name": "b9999",
                 "assets": [{"name": "llama-b9999-bin-win-cuda-12.4-x64.zip",
                             "browser_download_url": "https://example.invalid/cuda.zip",
                             "size": 1}]}]
    opener = FakeOpener(_releases_routes(b"", releases=releases))
    ok, msg = automod.install_runner(tmp_path, opener=opener, is_windows=True)
    assert ok is False
    # V32: with no pinned release in the list, the pinned tag's
    # direct URL is tried instead — and here it cannot be
    # reached, so the failure lands at the download, plainly.
    assert "Could not download the llama.cpp package" in msg


# ----------------------------------------------------------------
# Runner: Windows winget
# ----------------------------------------------------------------

def test_windows_winget_path(tmp_path, monkeypatch):
    installed = _make_executable(tmp_path / "winget-pkgs" / "llama.exe")
    run_calls = []
    done = {"installed": False}

    def fake_run(cmd, **kwargs):
        run_calls.append(cmd)
        done["installed"] = True  # winget "installed" it: now findable
        return SimpleNamespace(returncode=0)

    def fake_which(name):
        if name == "winget":
            return r"C:\Windows\System32\winget.exe"
        # Before winget runs, no llama binary exists anywhere.
        if done["installed"] and name in ("llama.exe", "llama"):
            return str(installed)
        return None

    monkeypatch.setattr(automod.shutil, "which", fake_which)
    ok, msg = automod.install_runner(tmp_path, run=fake_run, is_windows=True)
    assert ok is True, msg
    assert run_calls and run_calls[0][:2] == ["winget", "install"]
    dest = tmp_path / "bin" / "llama.exe"
    assert dest.exists()
    assert dest.read_bytes() == b"MZ fake binary"


def test_windows_winget_fails_falls_through_to_zip(tmp_path, monkeypatch):

    def fake_which(name):
        if name == "winget":
            return r"C:\Windows\System32\winget.exe"
        return None

    monkeypatch.setattr(automod.shutil, "which", fake_which)
    zip_bytes = _make_zip({"llama.exe": b"MZ fake llama"})
    opener = FakeOpener(_releases_routes(zip_bytes))

    def fake_run(cmd, **kwargs):
        # winget itself fails (exit 1) so the ZIP path runs;
        # the smoke test (--version) on the installed binary
        # answers fine.
        if cmd and cmd[0] == "winget":
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0, stderr=b"")

    ok, msg = automod.install_runner(tmp_path, run=fake_run, opener=opener, is_windows=True)
    assert ok is True, msg
    assert (tmp_path / "bin" / "llama.exe").exists()


# ----------------------------------------------------------------
# Runner: Linux/Mac source build
# ----------------------------------------------------------------

def test_linux_source_build(tmp_path, monkeypatch):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "install_runner.sh").write_text("#!/bin/bash\n")

    def fake_run(cmd, **kwargs):
        if cmd[:1] == ["bash"]:
            assert cmd[:2] == ["bash", str(tmp_path / "tools" / "install_runner.sh")]
            _make_executable(tmp_path / "bin" / "llama-server")
            return SimpleNamespace(returncode=0, stderr=b"")
        # The smoke test (--version) on the built binary.
        return SimpleNamespace(returncode=0, stderr=b"")

    ok, msg = automod.install_runner(tmp_path, run=fake_run, is_windows=False)
    assert ok is True, msg
    assert (tmp_path / "bin" / "llama-server").exists()


def test_linux_source_build_failure_is_plain(tmp_path, monkeypatch):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "install_runner.sh").write_text("#!/bin/bash\n")

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stderr=b"Need cmake and git first.")

    ok, msg = automod.install_runner(tmp_path, run=fake_run, is_windows=False)
    assert ok is False
    assert "did not work" in msg
    assert "INSTALL-README.md" in msg


# ----------------------------------------------------------------
# Model download: fetch_model.download_model
# ----------------------------------------------------------------

def test_model_download_completes(tmp_path):
    content = b"m" * 100
    opener = FakeOpener(_model_routes(content))
    ok, msg = fetchmod.download_model(tmp_path, opener=opener,
                                      expected_bytes=100)
    assert ok is True, msg
    final = tmp_path / "models" / fetchmod.MODEL_NAME
    assert final.exists()
    assert final.read_bytes() == content
    assert not (tmp_path / "models" / (fetchmod.MODEL_NAME + ".part")).exists()
    st = fetchmod.read_status(tmp_path)
    assert st["state"] == "complete"
    assert st["bytes"] == 100


def test_model_download_wrong_size_refused(tmp_path):
    content = b"m" * 50
    opener = FakeOpener(_model_routes(content))
    ok, msg = fetchmod.download_model(tmp_path, opener=opener,
                                      expected_bytes=100)
    assert ok is False
    assert "wrong size" in msg
    final = tmp_path / "models" / fetchmod.MODEL_NAME
    assert not final.exists(), "a half-file must never be a model"
    part = tmp_path / "models" / (fetchmod.MODEL_NAME + ".part")
    assert part.exists(), "the half-file is kept for another try"
    assert fetchmod.read_status(tmp_path)["state"] == "failed"


def test_model_download_resumes(tmp_path):
    content = b"m" * 100
    part = tmp_path / "models" / (fetchmod.MODEL_NAME + ".part")
    part.parent.mkdir(parents=True)
    part.write_bytes(content[:40])
    opener = FakeOpener(_model_routes(content))
    ok, msg = fetchmod.download_model(tmp_path, opener=opener,
                                      expected_bytes=100)
    assert ok is True, msg
    final = tmp_path / "models" / fetchmod.MODEL_NAME
    assert final.read_bytes() == content
    assert len(opener.requests) == 1
    assert opener.requests[0].get_header("Range") == "bytes=40-"


def test_model_download_server_ignores_range_restarts_clean(tmp_path):
    content = b"m" * 100
    part = tmp_path / "models" / (fetchmod.MODEL_NAME + ".part")
    part.parent.mkdir(parents=True)
    part.write_bytes(b"x" * 40)  # stale bytes from an old attempt
    opener = FakeOpener(_model_routes(content, support_range=False))
    ok, msg = fetchmod.download_model(tmp_path, opener=opener,
                                      expected_bytes=100)
    assert ok is True, msg
    final = tmp_path / "models" / fetchmod.MODEL_NAME
    assert final.read_bytes() == content, "must not mix two streams"


def test_model_download_part_already_whole_needs_no_network(tmp_path):
    content = b"m" * 100
    part = tmp_path / "models" / (fetchmod.MODEL_NAME + ".part")
    part.parent.mkdir(parents=True)
    part.write_bytes(content)

    def boom(req):
        raise AssertionError("network used")

    ok, msg = fetchmod.download_model(tmp_path, opener=boom,
                                      expected_bytes=100)
    assert ok is True, msg
    final = tmp_path / "models" / fetchmod.MODEL_NAME
    assert final.read_bytes() == content
    assert not part.exists()


def test_model_download_start_failure_is_plain(tmp_path):
    def boom(req):
        raise ConnectionError("no internet")

    ok, msg = fetchmod.download_model(tmp_path, opener=boom,
                                      expected_bytes=100)
    assert ok is False
    assert "did not start" in msg
    assert not (tmp_path / "models" / fetchmod.MODEL_NAME).exists()
    assert fetchmod.read_status(tmp_path)["state"] == "failed"


# ----------------------------------------------------------------
# Model download: start_model_download (the installer entry point)
# ----------------------------------------------------------------

def test_start_download_already_complete(tmp_path, monkeypatch):
    # An empty final file with the expected size patched to 0
    # and the expected hash patched to the hash of empty input:
    # the installer must not spawn a second download. (V32: the
    # "already" check is size AND hash, so both are patched.)
    models = tmp_path / "models"
    models.mkdir()
    (models / fetchmod.MODEL_NAME).write_bytes(b"")
    monkeypatch.setattr(automod, "MODEL_BYTES", 0)
    monkeypatch.setattr(
        automod, "MODEL_SHA256",
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca49"
        "5991b7852b855")  # sha256 of empty input
    spawns = []
    state, msg = automod.start_model_download(
        tmp_path, spawn=lambda cmd, cwd: spawns.append(cmd) or True)
    assert state == "already"
    assert "already there" in msg
    assert spawns == []


def test_start_download_spawns_detached(tmp_path):
    spawns = []
    state, msg = automod.start_model_download(
        tmp_path, spawn=lambda cmd, cwd: spawns.append((cmd, cwd)) or True)
    assert state == "started", msg
    assert "background" in msg
    assert "works now" in msg
    assert len(spawns) == 1
    cmd, cwd = spawns[0]
    assert "fetch_model.py" in cmd[-1]
    assert Path(cwd) == tmp_path


def test_start_download_spawn_failure_is_plain(tmp_path):
    state, msg = automod.start_model_download(
        tmp_path, spawn=lambda cmd, cwd: False)
    assert state == "failed"
    assert "by hand" in msg
    assert "fetch_model.py" in msg


def test_second_start_while_downloading(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / ".downloading").write_text(str(os.getpid()))
    fetchmod.write_status(tmp_path, "downloading", 40 * 1024 * 1024,
                          fetchmod.MODEL_BYTES, "Downloading.")
    spawns = []
    state, msg = automod.start_model_download(
        tmp_path, spawn=lambda cmd, cwd: spawns.append(cmd) or True)
    assert state == "downloading"
    assert "already downloading" in msg
    assert "40 MB" in msg
    assert spawns == []


def test_stale_lock_is_ignored(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    # A PID that is certainly dead: a huge number.
    (models / ".downloading").write_text("999999999")
    spawns = []
    state, msg = automod.start_model_download(
        tmp_path, spawn=lambda cmd, cwd: spawns.append(cmd) or True)
    assert state == "started", msg
    assert len(spawns) == 1


# ----------------------------------------------------------------
# fetch_model CLI: --status
# ----------------------------------------------------------------

def test_fetch_model_status_words(tmp_path, capsys):
    assert fetchmod.main(["--base", str(tmp_path), "--status"]) == 0
    assert "No starter-model download" in capsys.readouterr().out
    fetchmod.write_status(tmp_path, "downloading", 40 * 1024 * 1024,
                          fetchmod.MODEL_BYTES, "Downloading.")
    assert fetchmod.main(["--base", str(tmp_path), "--status"]) == 0
    out = capsys.readouterr().out
    assert "still downloading" in out
    assert "40 MB" in out
    assert "works now" in out
    fetchmod.write_status(tmp_path, "complete", fetchmod.MODEL_BYTES,
                          fetchmod.MODEL_BYTES, "Done.")
    assert fetchmod.main(["--base", str(tmp_path), "--status"]) == 0
    assert "downloaded and ready" in capsys.readouterr().out


def test_fetch_model_lock_roundtrip(tmp_path):
    lock = fetchmod.acquire_lock(tmp_path)
    assert lock is not None
    assert fetchmod.is_downloading(tmp_path) is True
    assert fetchmod.acquire_lock(tmp_path) is None
    fetchmod.release_lock(lock)
    assert fetchmod.is_downloading(tmp_path) is False
    assert fetchmod.acquire_lock(tmp_path) is not None
    fetchmod.release_lock(fetchmod._lock_path(tmp_path))


# ----------------------------------------------------------------
# Small models: hash-checked downloads (generalised download_model)
# ----------------------------------------------------------------

def test_download_model_hash_match(tmp_path):
    import hashlib
    content = b"e" * 100
    digest = hashlib.sha256(content).hexdigest()
    opener = FakeOpener(_model_routes(content))
    ok, msg = fetchmod.download_model(
        tmp_path, opener=opener, expected_bytes=100,
        expected_sha256=digest)
    assert ok is True, msg
    assert (tmp_path / "models" / fetchmod.MODEL_NAME).exists()


def test_download_model_hash_mismatch_refused(tmp_path):
    content = b"e" * 100
    opener = FakeOpener(_model_routes(content))
    ok, msg = fetchmod.download_model(
        tmp_path, opener=opener, expected_bytes=100,
        expected_sha256="0" * 64)
    assert ok is False
    assert "sha256" in msg
    final = tmp_path / "models" / fetchmod.MODEL_NAME
    assert not final.exists(), "a wrong-hash file must never be a model"
    assert (tmp_path / "models" / (fetchmod.MODEL_NAME + ".part")).exists()


def _fake_small_models():
    """Two tiny stand-ins for the MiniLM files, with real hashes."""
    import hashlib
    emb = b"e" * 50
    rer = b"r" * 60
    return [
        {"key": "embedder", "label": "Embedder",
         "name": "fake-embedder.gguf",
         "url": "https://example.invalid/embedder.gguf",
         "bytes": 50, "sha256": hashlib.sha256(emb).hexdigest(),
         "status_file": ".download-status-embedder.json"},
        {"key": "reranker", "label": "Reranker",
         "name": "fake-reranker.gguf",
         "url": "https://example.invalid/reranker.gguf",
         "bytes": 60, "sha256": hashlib.sha256(rer).hexdigest(),
         "status_file": ".download-status-reranker.json"},
    ], emb, rer


def test_small_models_download_both(tmp_path):
    specs, emb, rer = _fake_small_models()
    opener = FakeOpener([
        ("example.invalid/embedder",
         lambda req: FakeResponse(emb, status=200)),
        ("example.invalid/reranker",
         lambda req: FakeResponse(rer, status=200)),
    ])
    results = automod.install_small_models(tmp_path, opener=opener,
                                           models=specs)
    assert [(n, ok) for n, ok, _ in results] == [
        ("fake-embedder.gguf", True), ("fake-reranker.gguf", True)]
    assert (tmp_path / "models" / "fake-embedder.gguf").read_bytes() == emb
    assert (tmp_path / "models" / "fake-reranker.gguf").read_bytes() == rer
    assert fetchmod.read_status(
        tmp_path, ".download-status-embedder.json")["state"] == "complete"
    assert fetchmod.read_status(
        tmp_path, ".download-status-reranker.json")["state"] == "complete"


def test_small_models_wrong_hash_refuses_one_only(tmp_path):
    specs, emb, rer = _fake_small_models()
    specs[0]["sha256"] = "0" * 64  # embedder hash is wrong now
    opener = FakeOpener([
        ("example.invalid/embedder",
         lambda req: FakeResponse(emb, status=200)),
        ("example.invalid/reranker",
         lambda req: FakeResponse(rer, status=200)),
    ])
    results = automod.install_small_models(tmp_path, opener=opener,
                                           models=specs)
    assert results[0][1] is False
    assert "sha256" in results[0][2]
    assert not (tmp_path / "models" / "fake-embedder.gguf").exists()
    # The reranker still downloads: one failure never stops the other.
    assert results[1][1] is True
    assert (tmp_path / "models" / "fake-reranker.gguf").exists()


def test_small_models_wrong_size_refused(tmp_path):
    specs, emb, rer = _fake_small_models()
    opener = FakeOpener([
        ("example.invalid/embedder",
         lambda req: FakeResponse(emb[:10], status=200)),
        ("example.invalid/reranker",
         lambda req: FakeResponse(rer, status=200)),
    ])
    results = automod.install_small_models(tmp_path, opener=opener,
                                           models=specs)
    assert results[0][1] is False
    assert "wrong size" in results[0][2]
    assert not (tmp_path / "models" / "fake-embedder.gguf").exists()
    assert results[1][1] is True


def test_small_models_already_present_no_network(tmp_path):
    specs, emb, rer = _fake_small_models()
    models = tmp_path / "models"
    models.mkdir()
    (models / "fake-embedder.gguf").write_bytes(emb)
    (models / "fake-reranker.gguf").write_bytes(rer)

    def boom(req):
        raise AssertionError("network used")

    results = automod.install_small_models(tmp_path, opener=boom,
                                           models=specs)
    assert [(n, ok) for n, ok, _ in results] == [
        ("fake-embedder.gguf", True), ("fake-reranker.gguf", True)]
    assert "already there" in results[0][2]


def test_small_models_failure_never_raises(tmp_path):
    specs, _emb, _rer = _fake_small_models()

    def boom(req):
        raise ConnectionError("no internet")

    results = automod.install_small_models(tmp_path, opener=boom,
                                           models=specs)
    assert len(results) == 2
    for _name, ok, msg in results:
        assert ok is False
        assert "did not start" in msg


def test_small_models_real_specs_match_the_tree():
    """The production specs use the filenames, repos and hashes
    the tree already pins in tools/vector_search.py and
    tools/reranker.py — no second copy of the identity."""
    specs = automod._small_models()
    assert [s["name"] for s in specs] == [
        "all-MiniLM-L6-v2-Q4_K_M.gguf", "ms-marco-MiniLM-L6-v2-Q8_0.gguf"]
    assert specs[0]["bytes"] == 20999104
    assert specs[1]["bytes"] == 25281216
    assert specs[0]["sha256"].startswith("2ec4cee28a27")
    assert specs[1]["sha256"].startswith("abd9981017b2")
    assert "second-state/All-MiniLM-L6-v2-Embedding-GGUF" in specs[0]["url"]
    assert "toolittlecakes/ms-marco-MiniLM-L6-v2-Q8_0-GGUF" in specs[1]["url"]
    assert "ms-marco-minilm-l6-v2-q8_0.gguf" in specs[1]["url"]


# ----------------------------------------------------------------
# Installer ask-first gates (install.py helpers)
# ----------------------------------------------------------------

import install as installmod


def test_installer_starter_ask_yes_starts_download(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: True)
    monkeypatch.setattr(
        installmod.automod, "start_model_download",
        lambda base: calls.append(base) or ("started", "Downloading in the background."))
    state = installmod._install_starter_model(tmp_path, ask_fn=lambda q: True)
    assert state == "started"
    assert calls == [tmp_path]


def test_installer_starter_ask_no_downloads_nothing(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: True)
    monkeypatch.setattr(
        installmod.automod, "start_model_download",
        lambda base: calls.append(base) or ("started", "must not happen"))
    state = installmod._install_starter_model(tmp_path, ask_fn=lambda q: False)
    assert state == "skipped"
    assert calls == [], "a no must never start a download"
    out = capsys.readouterr().out
    assert "not downloaded" in out
    assert "still works" in out


def test_installer_runner_ask_yes_installs(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        installmod.automod, "find_runner", lambda base: None)
    monkeypatch.setattr(
        installmod.automod, "find_gpt4all", lambda python=None: False)
    monkeypatch.setattr(
        installmod.automod, "install_runner",
        lambda base: calls.append(base) or (True, "Runner installed."))
    assert installmod._install_runner(
        tmp_path, choose_fn=lambda rec: "llama",
        probe={"has_avx2": True}) is True
    assert calls == [tmp_path]


def test_installer_runner_ask_no_installs_nothing(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        installmod.automod, "find_runner", lambda base: None)
    monkeypatch.setattr(
        installmod.automod, "find_gpt4all", lambda python=None: False)
    monkeypatch.setattr(
        installmod.automod, "install_runner",
        lambda base: calls.append(base) or (True, "must not happen"))
    assert installmod._install_runner(
        tmp_path, choose_fn=lambda rec: None,
        probe={"has_avx2": True}) is False
    assert calls == [], "a no must never install anything"
    out = capsys.readouterr().out
    assert "nothing was installed" in out


def test_installer_small_models_still_automatic_no_ask(tmp_path, monkeypatch):
    # No ask function exists on this path at all: the pair installs
    # during install, no asking — per Bunny Nov 13 ~03:38 ("they
    # are in no matter what"). The gate is that the helper runs
    # the download without any ask step.
    calls = []
    monkeypatch.setattr(
        installmod.automod, "install_small_models",
        lambda base: calls.append(base) or [("fake.gguf", True, "Fake model ready.")])
    installmod._install_small_models(tmp_path)
    assert calls == [tmp_path]


def _gpu_step_base(tmp_path):
    # The tester's PC, in miniature: runner recorded as llama, no
    # GPU choice recorded yet, a Vulkan card found — on a machine
    # with a Vulkan driver (the probe says so; the sandbox has
    # none, so the driver situation is part of the mock).
    from tools import runner_choice as _rcmod
    ok, err = _rcmod.write_record(tmp_path, "llama", how="test")
    assert ok, err
    return {"found": True, "backend": "vulkan",
            "name": "Radeon RX550/550 Series", "vram_gb": None,
            "vulkan_available": True}


def test_installer_gpu_step_no_ask_fn_does_not_crash(tmp_path, monkeypatch):
    # Bug found by a real tester (Nov 16): the shipped V28 installer
    # crashed on any PC with a usable graphics card, at the
    # graphics-card question. install.py read `ask = ask_fn or ask`
    # — Python treats `ask` as a local for the whole function, so
    # with ask_fn=None (exactly how main() calls it) the fallback
    # read a local with no value yet -> UnboundLocalError. The
    # sibling _install_starter_model does it right
    # (`ask_fn = ask_fn or ask`). No test covered _install_gpu_step,
    # and the line is only reached when a usable GPU is detected —
    # the sandbox and the T430 have none, so the step returned early.
    from tools import gpu as _gpumod
    probe = _gpu_step_base(tmp_path)
    # The owner says no — the fallback ask is the module-level ask,
    # stubbed here so the test never reads stdin. What is pinned is
    # that the fallback resolves at all: before the fix this raised
    # UnboundLocalError before any question was asked.
    monkeypatch.setattr(installmod, "ask",
                        lambda q, default_no=True: False)
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    rec = _gpumod.read_choice(tmp_path)
    assert rec is not None and rec.get("enabled") is False
    assert rec.get("backend") == "vulkan"


def test_installer_gpu_step_no_ask_fn_yes_downloads(tmp_path, monkeypatch):
    # The same fallback, through the yes branch: the owner says yes,
    # the runner installs, the step returns what the install did.
    probe = _gpu_step_base(tmp_path)
    calls = []
    monkeypatch.setattr(installmod, "ask",
                        lambda q, default_no=True: True)
    monkeypatch.setattr(
        installmod.automod, "install_gpu_runner",
        lambda base, backend=None: calls.append((base, backend))
        or (True, "Graphics-card runner installed."))
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    assert calls == [(tmp_path, "vulkan")]


def test_installer_gpu_step_kepler_downloads_vulkan(tmp_path, monkeypatch):
    # Old NVIDIA (Bunny, Nov 16): a Kepler card must never be
    # offered the CUDA runner — it cannot load it. The step
    # downgrades the raw CUDA probe to Vulkan and downloads
    # that instead. The installer and the brain use the same
    # decision (tools/gpu.apply_card_age).
    _gpu_step_base(tmp_path)  # runner recorded as llama
    probe = {"found": True, "backend": "cuda",
             "name": "NVIDIA GeForce GTX 680", "vram_gb": 2.0,
             "vulkan_available": True}
    calls = []
    monkeypatch.setattr(installmod, "ask",
                        lambda q, default_no=True: True)
    monkeypatch.setattr(
        installmod.automod, "install_gpu_runner",
        lambda base, backend=None: calls.append((base, backend))
        or (True, "Graphics-card runner installed."))
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    assert calls == [(tmp_path, "vulkan")]


def test_installer_gpu_step_fermi_without_driver_is_cpu(
        tmp_path, monkeypatch):
    # Fermi with no Vulkan driver: genuinely unworkable — the
    # step says CPU plainly, downloads nothing, and records
    # no card choice.
    from tools import gpu as _gpumod
    _gpu_step_base(tmp_path)  # runner recorded as llama
    probe = {"found": True, "backend": "cuda",
             "name": "NVIDIA GeForce GTX 580", "vram_gb": 1.5,
             "vulkan_available": False}
    calls = []
    monkeypatch.setattr(installmod, "ask",
                        lambda q, default_no=True: True)
    monkeypatch.setattr(
        installmod.automod, "install_gpu_runner",
        lambda base, backend=None: calls.append((base, backend))
        or (True, "Graphics-card runner installed."))
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    assert calls == []
    assert _gpumod.read_choice(tmp_path) is None


def test_installer_gpu_step_says_so_on_battery(
        tmp_path, monkeypatch, capsys):
    # A laptop on battery: the step says so plainly before
    # asking — the card may throttle or power off.
    probe = _gpu_step_base(tmp_path)
    monkeypatch.setattr(
        "tools.gpu.power_status",
        lambda *a, **k: {"on_battery": True, "battery_percent": 42,
                         "how": "sysfs"})
    monkeypatch.setattr(installmod, "ask",
                        lambda q, default_no=True: False)
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    assert "on battery power" in capsys.readouterr().out


# ----------------------------------------------------------------
# Installer: disk space (Bunny Nov 16 ~18:28 — "any PC or server",
# low-end includes little disk)
# ----------------------------------------------------------------

def test_enough_disk_true_false_and_unknown(tmp_path, monkeypatch):
    from types import SimpleNamespace
    # Free 4 GB: room for the 2.71 GB starter model + headroom.
    monkeypatch.setattr(
        automod.shutil, "disk_usage",
        lambda p: SimpleNamespace(total=10 * 1024 ** 3,
                                  used=6 * 1024 ** 3,
                                  free=4 * 1024 ** 3))
    assert automod.enough_disk(tmp_path, automod.MODEL_BYTES) is True
    # Free 2 GB: not room for 2.71 GB + 100 MB headroom.
    monkeypatch.setattr(
        automod.shutil, "disk_usage",
        lambda p: SimpleNamespace(total=10 * 1024 ** 3,
                                  used=8 * 1024 ** 3,
                                  free=2 * 1024 ** 3))
    assert automod.enough_disk(tmp_path, automod.MODEL_BYTES) is False
    # Free 500 MB: not room for 2.71 GB + 100 MB headroom.
    monkeypatch.setattr(
        automod.shutil, "disk_usage",
        lambda p: SimpleNamespace(total=10 * 1024 ** 3,
                                  used=9500 * 1024 * 2,
                                  free=500 * 1024 * 1024))
    assert automod.enough_disk(tmp_path, automod.MODEL_BYTES) is False
    # Unmeasurable: never blocks the install.
    monkeypatch.setattr(
        automod, "disk_free_bytes", lambda p: None)
    assert automod.enough_disk(tmp_path, automod.MODEL_BYTES) is True


def test_disk_free_bytes_bad_path_is_none():
    assert automod.disk_free_bytes("/nonexistent-wren-disk-check") is None


def test_installer_starter_skips_when_disk_full(tmp_path, monkeypatch,
                                                capsys):
    calls = []
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: False)
    monkeypatch.setattr(
        installmod.automod, "start_model_download",
        lambda base: calls.append(base) or ("started", "must not happen"))
    state = installmod._install_starter_model(
        tmp_path, ask_fn=lambda q: True)
    assert state == "skipped"
    assert calls == [], "a full disk must never start a download"
    out = capsys.readouterr().out
    assert "not enough free disk space" in out
    assert "2.71 GB" in out


def test_installer_small_models_skip_when_disk_full(tmp_path, monkeypatch,
                                                    capsys):
    calls = []
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: False)
    monkeypatch.setattr(
        installmod.automod, "install_small_models",
        lambda base: calls.append(base) or [("fake.gguf", True, "must not happen")])
    installmod._install_small_models(tmp_path)
    assert calls == [], "a full disk must never start the downloads"
    out = capsys.readouterr().out
    assert "Not enough free disk space" in out
    assert "46 MB" in out


def test_installer_gpu_step_skips_download_when_disk_full(
        tmp_path, monkeypatch, capsys):
    probe = _gpu_step_base(tmp_path)
    calls = []
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: False)
    monkeypatch.setattr(installmod, "ask",
                        lambda q, default_no=True: True)
    monkeypatch.setattr(
        installmod.automod, "install_gpu_runner",
        lambda base, backend=None: calls.append((base, backend))
        or (True, "must not happen"))
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    assert calls == [], "a full disk must never start the download"
    assert "Not enough free disk space" in capsys.readouterr().out


# ----------------------------------------------------------------
# Installer: ffmpeg + daemon service — a missing installer tool
# must be a plain message, never a crash (Bunny Nov 16 ~18:28)
# ----------------------------------------------------------------

def test_installer_ffmpeg_missing_winget_is_plain_not_a_crash(
        tmp_path, monkeypatch, capsys):
    def raising_run(cmd, **kwargs):
        raise FileNotFoundError("winget")

    assert installmod._install_ffmpeg(
        tmp_path, ask_fn=lambda q: True, run=raising_run,
        which=lambda name: None, os_name="nt") is False
    out = capsys.readouterr().out
    assert "winget is not on this computer" in out
    assert "still fine" in out


def test_installer_ffmpeg_missing_brew_is_plain(tmp_path, capsys):
    def raising_run(cmd, **kwargs):
        raise FileNotFoundError("brew")

    assert installmod._install_ffmpeg(
        tmp_path, ask_fn=lambda q: True, run=raising_run,
        which=lambda name: None, os_name="posix",
        platform="darwin") is False
    assert "Homebrew is not on this Mac" in capsys.readouterr().out


def test_installer_ffmpeg_missing_sudo_is_plain(tmp_path, capsys):
    def raising_run(cmd, **kwargs):
        raise FileNotFoundError("sudo")

    assert installmod._install_ffmpeg(
        tmp_path, ask_fn=lambda q: True, run=raising_run,
        which=lambda name: None, os_name="posix",
        platform="linux") is False
    out = capsys.readouterr().out
    assert "sudo or apt is not on this Linux" in out


def test_installer_ffmpeg_present_needs_no_install(tmp_path):
    calls = []
    assert installmod._install_ffmpeg(
        tmp_path, ask_fn=lambda q: True,
        run=lambda cmd, **k: calls.append(cmd),
        which=lambda name: "/usr/bin/ffmpeg") is True
    assert calls == []


def test_installer_ffmpeg_success_and_decline(tmp_path, capsys):
    from types import SimpleNamespace
    assert installmod._install_ffmpeg(
        tmp_path, ask_fn=lambda q: True,
        run=lambda cmd, **k: SimpleNamespace(returncode=0),
        which=lambda name: None) is True
    assert "ffmpeg installed." in capsys.readouterr().out
    calls = []
    assert installmod._install_ffmpeg(
        tmp_path, ask_fn=lambda q: False,
        run=lambda cmd, **k: calls.append(cmd),
        which=lambda name: None) is False
    assert calls == [], "a no must never run an installer"


def test_installer_daemon_non_windows_says_so(tmp_path, capsys):
    assert installmod._install_daemon_service(
        tmp_path, "python", ask_fn=lambda q: True,
        is_windows=False) is False
    assert "Windows-only" in capsys.readouterr().out


def test_installer_daemon_schtasks_missing_is_plain(tmp_path, capsys):
    def raising_run(cmd, **kwargs):
        raise FileNotFoundError("schtasks")

    assert installmod._install_daemon_service(
        tmp_path, "python", ask_fn=lambda q: True, run=raising_run,
        is_windows=True) is False
    out = capsys.readouterr().out
    assert "schtasks is not on" in out
    assert "still fine" in out


def test_installer_daemon_success(tmp_path, capsys):
    from types import SimpleNamespace
    assert installmod._install_daemon_service(
        tmp_path, "python", ask_fn=lambda q: True,
        run=lambda cmd, **k: SimpleNamespace(returncode=0),
        is_windows=True) is True
    assert "Daemon service installed" in capsys.readouterr().out


# ----------------------------------------------------------------
# Installer: low-memory plain line (Bunny Nov 16 ~18:28)
# ----------------------------------------------------------------

def test_say_memory_line_warns_under_8gb(capsys):
    # V40.10: the 4B starter needs about 3 GB free, so the
    # warning fires under 8 GiB total — a 4–6 GiB machine
    # rarely has 3 GB free once the OS is up.
    installmod._say_memory_line(
        probe={"total_ram_bytes": 2 * 1024 ** 3})
    out = capsys.readouterr().out
    assert "about 2.0 GB of memory" in out
    assert "3 GB free" in out
    installmod._say_memory_line(
        probe={"total_ram_bytes": 6 * 1024 ** 3})
    out = capsys.readouterr().out
    assert "about 6.0 GB of memory" in out
    assert "3 GB free" in out


def test_say_memory_line_quiet_at_8gb_and_when_unknown(capsys):
    installmod._say_memory_line(
        probe={"total_ram_bytes": 8 * 1024 ** 3})
    assert capsys.readouterr().out == ""
    installmod._say_memory_line(
        probe={"total_ram_bytes": 16 * 1024 ** 3})
    assert capsys.readouterr().out == ""
    installmod._say_memory_line(probe={})
    assert capsys.readouterr().out == ""
    installmod._say_memory_line(probe=None) if False else None


# ----------------------------------------------------------------
# Installer: the real runner build script on a machine with no
# nproc (macOS) — stub git/cmake/sysctl, nproc absent from PATH
# ----------------------------------------------------------------

def test_real_runner_script_builds_without_nproc(tmp_path, monkeypatch):
    import os
    import shutil
    import subprocess
    real_script = (Path(automod.__file__).resolve().parent
                   / "install_runner.sh")
    assert real_script.is_file()
    stubdir = tmp_path / "stubs"
    stubdir.mkdir()
    # No nproc anywhere on this PATH: git, cmake, sysctl are
    # stubs; rm/mkdir/cp/dirname are symlinks to the real tools.
    for name in ("rm", "mkdir", "cp", "dirname", "chmod"):
        os.symlink(shutil.which(name), stubdir / name)
    (stubdir / "git").write_text(
        "#!/bin/sh\nmkdir -p /tmp/llama.cpp\n"
        "# The V32 commit pin runs `git -C /tmp/llama.cpp rev-parse\n"
        "# HEAD`: answer with the pinned commit (the value in\n"
        "# tools/install_runner.sh EXPECTED_COMMIT).\n"
        "if [ \"$1\" = \"-C\" ]; then "
        "echo 8642541b255bfb5dc39cd351a178be09013a55d6; fi\n")
    (stubdir / "sysctl").write_text("#!/bin/sh\necho 4\n")
    (stubdir / "cmake").write_text(
        "#!/bin/sh\n"
        "jobs_out=\"$JOBS_OUT\"\n"
        "if [ \"$1\" = \"--build\" ]; then\n"
        "  prev=\"\"\n"
        "  for a in \"$@\"; do\n"
        "    if [ \"$prev\" = \"-j\" ]; then echo \"$a\" > \"$jobs_out\"; fi\n"
        "    prev=\"$a\"\n"
        "  done\n"
        "  mkdir -p /tmp/llama.cpp/build/bin\n"
        "  printf '#!/bin/sh\\necho llama-server version 0.8.0 stub\\n' "
        "> /tmp/llama.cpp/build/bin/llama-server\n"
        "  chmod +x /tmp/llama.cpp/build/bin/llama-server\n"
        "  mkdir -p /tmp/llama.cpp/build-generic/bin\n"
        "  printf '#!/bin/sh\\necho llama-server version 0.8.0 stub\\n' "
        "> /tmp/llama.cpp/build-generic/bin/llama-server\n"
        "  chmod +x /tmp/llama.cpp/build-generic/bin/llama-server\n"
        "fi\n"
        "exit 0\n")
    for name in ("git", "sysctl", "cmake"):
        os.chmod(stubdir / name, 0o755)
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    shutil.copy2(real_script, tools_dir / "install_runner.sh")
    jobs_file = tmp_path / "jobs.txt"
    env = {"PATH": str(stubdir), "JOBS_OUT": str(jobs_file)}
    r = subprocess.run(["/bin/bash", str(tools_dir / "install_runner.sh")],
                       cwd=str(tmp_path), env=env, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "bin" / "llama-server").is_file()
    # The hardware-swap generic runner (Nov 21) is a second build
    # out of /tmp/llama.cpp/build-generic — the stub creates both
    # binaries, and the script must land both runners.
    assert (tmp_path / "bin" / "llama-server-generic").is_file()
    # The build used the sysctl count (4), not an empty -j:
    # nproc was never on the PATH at all.
    assert jobs_file.read_text().strip() == "4"


# ----------------------------------------------------------------
# GPU: the Vulkan backup runner (Bunny Nov 16 ~19:41 — future
# cards whose CUDA build cannot load fall back to Vulkan)
# ----------------------------------------------------------------

def _vulkan_routes(zip_bytes):
    import hashlib as _hashlib
    releases = [
        {"tag_name": "b9999",
         "assets": [{"name": "llama-b9999-bin-win-vulkan-x64.zip",
                     "browser_download_url":
                         "https://example.invalid/vulkan.zip",
                     # V32: the download is hash-verified when the
                     # release API publishes a digest — and an
                     # unverified download with no model to test
                     # it with does not count as installed.
                     "digest": "sha256:" + _hashlib.sha256(
                         zip_bytes).hexdigest(),
                     "size": len(zip_bytes)}]},
    ]

    def serve_releases(req):
        return FakeResponse(json.dumps(releases).encode(), status=200)

    def serve_zip(req):
        return FakeResponse(zip_bytes, status=200)

    return [("api.github.com", serve_releases),
            ("example.invalid/vulkan.zip", serve_zip)]


def test_install_gpu_spare_lands_in_gpu_vulkan(tmp_path):
    zip_bytes = _make_zip({"llama-server.exe": b"MZ fake vulkan"})
    opener = FakeOpener(_vulkan_routes(zip_bytes))
    ok, msg = automod.install_gpu_spare(
        tmp_path, opener=opener, is_windows=True,
        run=lambda cmd, **k: SimpleNamespace(returncode=0))
    assert ok is True, msg
    dest = tmp_path / "bin" / "gpu-vulkan" / "llama-server.exe"
    assert dest.is_file()
    assert "Vulkan backup runner installed" in msg
    assert automod.find_gpu_spare(tmp_path) == str(dest)
    # The primary dir is untouched — no primary was installed.
    assert not (tmp_path / "bin" / "gpu").exists()


def test_install_gpu_spare_already_there_is_kept(tmp_path):
    _make_executable(tmp_path / "bin" / "gpu-vulkan" / "llama-server")
    # V32: the spare is re-validated (--version) before it is
    # kept; the fake binary is not real code, so the run is faked.
    ok, msg = automod.install_gpu_spare(
        tmp_path, is_windows=True,
        run=lambda cmd, **k: SimpleNamespace(returncode=0))
    assert ok is True
    assert "already there" in msg


def test_install_gpu_spare_needs_no_vulkan_package_for_metal(tmp_path):
    # needs_gpu_package("vulkan") is False on macOS-shaped
    # calls only via the platform check; here the spare is
    # refused because the machine has no Vulkan backend to
    # fall back from — simulated by a macOS platform.
    import sys as _sys
    real = _sys.platform
    try:
        _sys.platform = "darwin"
        ok, msg = automod.install_gpu_spare(tmp_path)
    finally:
        _sys.platform = real
    assert ok is False
    assert "Metal" in msg


def _cuda_step_base(tmp_path):
    # A CUDA card with the runner recorded as llama and no
    # GPU choice yet — the step's probe is a current NVIDIA
    # card, so the spare question is reached.
    from tools import runner_choice as _rcmod
    ok, err = _rcmod.write_record(tmp_path, "llama", how="test")
    assert ok, err
    return {"found": True, "backend": "cuda",
            "name": "NVIDIA GeForce RTX 5090", "vram_gb": 16.0,
            "vulkan_available": True}


def test_installer_gpu_step_offers_vulkan_spare_after_cuda(
        tmp_path, monkeypatch):
    probe = _cuda_step_base(tmp_path)
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: True)
    monkeypatch.setattr(installmod, "ask",
                        lambda q, default_no=True: True)
    monkeypatch.setattr(
        installmod.automod, "install_gpu_runner",
        lambda base, backend=None: (True, "Runner installed."))
    spare_calls = []
    monkeypatch.setattr(
        installmod.automod, "install_gpu_spare",
        lambda base: spare_calls.append(base)
        or (True, "Vulkan backup runner installed."))
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    assert spare_calls == [tmp_path]


def test_installer_gpu_step_spare_decline_installs_nothing(
        tmp_path, monkeypatch, capsys):
    probe = _cuda_step_base(tmp_path)
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: True)
    answers = iter([True, False])  # yes to the runner, no to the spare
    monkeypatch.setattr(
        installmod, "ask",
        lambda q, default_no=True: next(answers))
    monkeypatch.setattr(
        installmod.automod, "install_gpu_runner",
        lambda base, backend=None: (True, "Runner installed."))
    spare_calls = []
    monkeypatch.setattr(
        installmod.automod, "install_gpu_spare",
        lambda base: spare_calls.append(base)
        or (True, "must not happen"))
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    assert spare_calls == []
    assert "No Vulkan backup runner" in capsys.readouterr().out


def test_installer_gpu_step_spare_not_asked_when_already_there(
        tmp_path, monkeypatch):
    probe = _cuda_step_base(tmp_path)
    _make_executable(tmp_path / "bin" / "gpu-vulkan" / "llama-server")
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: True)
    asked = []
    monkeypatch.setattr(
        installmod, "ask",
        lambda q, default_no=True: asked.append(q) or True)
    monkeypatch.setattr(
        installmod.automod, "install_gpu_runner",
        lambda base, backend=None: (True, "Runner installed."))
    spare_calls = []
    monkeypatch.setattr(
        installmod.automod, "install_gpu_spare",
        lambda base: spare_calls.append(base)
        or (True, "must not happen"))
    assert installmod._install_gpu_step(
        tmp_path, ask_fn=None, probe=probe) is True
    assert spare_calls == []
    # Only the primary question was asked — the spare was
    # already there, so it was never offered again.
    assert len(asked) == 1
    assert "graphics-card runner" in asked[0]


# ----------------------------------------------------------------
# Installer audit fixes (deep thorough testing, Nov 16) — probe
# tests for A1, A2, A5, A3, B7
# ----------------------------------------------------------------

def test_daemon_schtasks_command_is_absolute_and_quoted(
        tmp_path, monkeypatch, capsys):
    # A1: a scheduled task runs with a working directory that is
    # NOT the Wren folder, so a relative "main.py" is never found,
    # and an unquoted python path breaks on folders with spaces.
    # The /tr value must be the absolute, quoted python AND the
    # absolute, quoted main.py — the old form was
    # `f"{py} main.py daemon start"`.
    calls = []

    class R:
        returncode = 0

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return R()

    ok = installmod._install_daemon_service(
        tmp_path, "C:\\Python312\\python.exe",
        ask_fn=lambda q: True, run=fake_run, is_windows=True)
    assert ok is True
    # Two calls now: the create, then the verify query.
    assert len(calls) == 2
    argv = calls[0]
    assert argv[0] == "schtasks"
    assert "/create" in argv and "/tn" in argv and "Wren daemon" in argv
    tr = argv[argv.index("/tr") + 1]
    assert tr == '"C:\\Python312\\python.exe" "%s" daemon start' % (
        tmp_path / "main.py")
    # The old broken form — a bare relative main.py — is gone.
    assert "main.py daemon start" not in tr
    # The main.py is the one in THIS install (the base passed
    # in), not the tree install.py was loaded from.
    assert str(installmod.BASE) not in tr
    assert calls[1][:4] == ["schtasks", "/query", "/tn", "Wren daemon"]


def test_daemon_failure_message_shows_the_same_command(
        tmp_path, capsys):
    # A1, failure path: when schtasks refuses, the by-hand line
    # must carry the same absolute, quoted command — a broken
    # copy-paste would send the owner down the same hole.
    class R:
        returncode = 1

    ok = installmod._install_daemon_service(
        tmp_path, "C:\\Python312\\python.exe",
        ask_fn=lambda q: True,
        run=lambda argv, **k: R(), is_windows=True)
    assert ok is False
    out = capsys.readouterr().out
    assert "The service did not install" in out
    assert '"C:\\Python312\\python.exe" "%s" daemon start' % (
        tmp_path / "main.py") in out


def test_daemon_create_ok_but_query_fails_is_not_installed(
        tmp_path, capsys):
    # A zero exit from schtasks is not proof the task exists:
    # when the verify query says it is not there, the install
    # does not claim success.
    calls = []

    class Ok:
        returncode = 0

    class Missing:
        returncode = 1

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return Ok() if "/create" in argv else Missing()

    ok = installmod._install_daemon_service(
        tmp_path, "C:\\Python312\\python.exe",
        ask_fn=lambda q: True, run=fake_run, is_windows=True)
    assert ok is False
    assert "not there when checked" in capsys.readouterr().out
    assert len(calls) == 2


def test_pillow_on_mac_downloads_from_pypi_automatically(
        tmp_path, monkeypatch, capsys):
    # A2 (V36): there is no wheels/mac folder — the manylinux wheel in
    # wheels/linux cannot install on a Mac. The installer must
    # never try it; it downloads Pillow from PyPI on its own,
    # no asking, and says so plainly. Newest first (V36, Nov 18):
    # PyPI is tried first, so on a Mac it is the only call.
    (tmp_path / "wheels" / "linux").mkdir(parents=True)
    (tmp_path / "wheels" / "linux" /
     "pillow-12.2.0-cp312-cp312-manylinux_2_17_x86_64.whl").write_bytes(
         b"fake wheel")
    calls = []
    monkeypatch.setattr(sys, "platform", "darwin")
    ok = installmod._ensure_pillow(
        "python3",
        run=lambda *a, **k: calls.append(("run", a[0])) or
        SimpleNamespace(returncode=0),
        base=tmp_path)
    assert ok is True
    pip_calls = [c for _tag, c in calls if "install" in c]
    assert len(pip_calls) == 1
    assert "pip" in pip_calls[0] and "Pillow" in pip_calls[0]
    assert "--no-index" not in pip_calls[0]
    assert "--find-links" not in pip_calls[0]
    assert "Pillow installed" in capsys.readouterr().out


def test_pillow_linux_wheel_installs_automatically(
        tmp_path, monkeypatch, capsys):
    # Newest first (V36, Nov 18): PyPI is tried first; when it
    # cannot be reached, the bundled wheel installs offline
    # with no asking at all, and the step reports it.
    (tmp_path / "wheels" / "linux").mkdir(parents=True)
    (tmp_path / "wheels" / "linux" /
     "pillow-12.2.0-cp312-cp312-manylinux_2_17_x86_64.whl").write_bytes(
         b"fake wheel")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "-c" in cmd:
            return SimpleNamespace(returncode=1, stdout=b"")
        # The PyPI call fails (no internet); the bundled call works.
        if "--find-links" in cmd:
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(returncode=1)

    ok = installmod._ensure_pillow("python3", run=fake_run, base=tmp_path)
    assert ok is True
    pip_calls = [c for c in calls if "install" in c]
    assert len(pip_calls) == 2
    assert "--no-index" in pip_calls[-1]
    assert "Pillow installed from the bundled wheel" in \
        capsys.readouterr().out


class _FakeVersion(tuple):
    """sys.version_info stand-in: slicing works and so do
    .major / .minor (the real structseq cannot be built)."""

    @property
    def major(self):
        return self[0]

    @property
    def minor(self):
        return self[1]


def test_pillow_cp313_wheel_installs_automatically(
        tmp_path, monkeypatch, capsys):
    # V33 (gap 13): on Python 3.13 the Pillow wheel comes from
    # wheels/cp313-linux (cp313-win on Windows), not the 3.12
    # folder — when PyPI cannot be reached, pip is called with
    # that folder, no asking.
    (tmp_path / "wheels" / "cp313-linux").mkdir(parents=True)
    (tmp_path / "wheels" / "cp313-linux" /
     "pillow-12.2.0-cp313-cp313-manylinux2014_x86_64.whl").write_bytes(
         b"fake wheel")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "-c" in cmd:
            return SimpleNamespace(returncode=1, stdout=b"")
        if "--find-links" in cmd:
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 13, 0, "final", 0)))
    ok = installmod._ensure_pillow("python3", run=fake_run, base=tmp_path)
    assert ok is True
    pip_calls = [c for c in calls if "install" in c]
    assert len(pip_calls) == 2
    link = pip_calls[1][pip_calls[1].index("--find-links") + 1]
    assert "cp313-linux" in link
    assert "Pillow installed" in capsys.readouterr().out


def test_pillow_unbundled_python_downloads_from_pypi(
        tmp_path, monkeypatch, capsys):
    # A Python with no bundled wheel (3.16 here — 3.14 has one
    # since V36) downloads Pillow from PyPI on its own, no
    # asking, and says so plainly — never just a pip command.
    (tmp_path / "wheels" / "linux").mkdir(parents=True)
    (tmp_path / "wheels" / "linux" /
     "pillow-12.2.0-cp312-cp312-manylinux_2_17_x86_64.whl").write_bytes(
         b"fake wheel")
    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 16, 0, "final", 0)))
    calls = []
    ok = installmod._ensure_pillow(
        "python3",
        run=lambda *a, **k: calls.append(a[0]) or
        SimpleNamespace(returncode=0, stdout=b"13.0.0\n"),
        base=tmp_path)
    assert ok is True
    pip_calls = [c for c in calls if "install" in c]
    assert len(pip_calls) == 1
    assert "--no-index" not in pip_calls[0]
    assert "--find-links" not in pip_calls[0]
    assert pip_calls[0][-1] == "Pillow"
    assert "Pillow installed" in capsys.readouterr().out


def test_pillow_rerun_upgrades_to_newest_from_pypi(
        tmp_path, monkeypatch, capsys):
    # V36, Nov 18 (installer guarantee): re-running the
    # installer UPDATES Pillow to the newest that works — it
    # checks the installed version, upgrades when PyPI has a
    # newer one, and says plainly what it did.
    calls = []
    versions = iter(["12.2.0", "13.0.0"])

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "-c" in cmd:
            return SimpleNamespace(
                returncode=0,
                stdout=("%s\n" % next(versions)).encode())
        return SimpleNamespace(returncode=0)

    ok = installmod._ensure_pillow("python3", run=fake_run, base=tmp_path)
    assert ok is True
    out = capsys.readouterr().out
    assert "Pillow updated to 13.0.0" in out
    assert "newest from PyPI" in out


def test_pillow_rerun_keeps_working_pillow_when_pypi_is_down(
        tmp_path, monkeypatch, capsys):
    # ...and never breaks a working piece to chase a new one:
    # PyPI unreachable + Pillow already installed = keep it and
    # say so plainly. No bundled call is made for a Pillow that
    # already works.
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "-c" in cmd:
            return SimpleNamespace(returncode=0, stdout=b"12.2.0\n")
        return SimpleNamespace(returncode=1)

    ok = installmod._ensure_pillow("python3", run=fake_run, base=tmp_path)
    assert ok is True
    assert "Pillow stayed at 12.2.0" in capsys.readouterr().out
    assert not any("--find-links" in c for c in calls)


def test_voice_wheels_cp313_uses_both_find_links(
        tmp_path, monkeypatch, capsys):
    # V33 (gap 13) + V36 (Nov 18, newest-first): on Python 3.13
    # the PyPI download is tried first; with no network it
    # fails, and the bundled fallback is given BOTH the cp313
    # folder (platform wheels) and the 3.12 folder (the shared
    # version-agnostic wheels) as --find-links, so pip can
    # find the whole set offline.
    (tmp_path / "wheels" / "cp313-linux").mkdir(parents=True)
    (tmp_path / "wheels" / "cp313-linux" /
     "numpy-2.2.6-cp313-cp313-manylinux_2_17_x86_64.whl").write_bytes(
         b"fake wheel")
    (tmp_path / "wheels" / "linux").mkdir(parents=True)
    (tmp_path / "wheels" / "linux" /
     "vosk-0.3.45-py3-none-manylinux_2_12_x86_64.whl").write_bytes(
         b"fake wheel")
    calls = []
    state = {"offline": False}
    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 13, 0, "final", 0)))
    monkeypatch.setattr(
        installmod.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=1))

    def fake_run(*a, **k):
        cmd = a[0]
        calls.append(cmd)
        if cmd[1] == "-m":
            if "--no-index" in cmd:
                state["offline"] = True
                return SimpleNamespace(returncode=0)
            return SimpleNamespace(returncode=1)  # no network
        # An import probe: true only once the offline install ran.
        return SimpleNamespace(
            returncode=0 if state["offline"] else 1)

    ok = installmod._install_voice_wheels(
        "python3", run=fake_run, base=tmp_path)
    assert ok is True
    # 7 PyPI attempts + whole-set probe + 7 one-each missing
    # probes + 1 offline install + whole-set probe.
    assert len(calls) == 17
    offline = [c for c in calls if "--no-index" in c]
    assert len(offline) == 1
    links = [offline[0][i + 1] for i, a in enumerate(offline[0])
             if a == "--find-links"]
    assert any("cp313-linux" in link for link in links)
    assert any(Path(link).name == "linux" for link in links)
    assert "from the bundled wheels" in capsys.readouterr().out


def test_voice_wheels_unbundled_python_downloads_from_pypi(
        tmp_path, monkeypatch, capsys):
    # V36 (new Pythons): on Python 3.14 with no bundled wheels
    # for it, the installer downloads the voice packages from
    # PyPI on its own, one package at a time, and says so
    # plainly — never just a pip command. Newest first (V36,
    # Nov 18): the download is tried before any bundled
    # fallback, so on a Python with no wheels the download
    # simply is the install.
    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 14, 0, "final", 0)))
    monkeypatch.setattr(
        installmod.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=1))
    calls = []
    ok = installmod._install_voice_wheels(
        "python3", run=lambda *a, **k: calls.append(a[0]) or
        SimpleNamespace(returncode=0),
        base=tmp_path)
    assert ok is True
    # Seven per-package PyPI installs, then the import proof.
    assert len(calls) == 8
    for cmd in calls:
        assert "--no-index" not in cmd
        assert "--find-links" not in cmd
        if cmd[1] == "-m":
            assert cmd[:4] == ["python3", "-m", "pip", "install"]
    assert [c[-1] for c in calls if len(c) > 1 and c[1] == "-m"] == [
        "vosk", "sounddevice", "numpy", "onnxruntime",
        "piper-tts", "pyttsx3", "requests"]
    assert calls[-1][1] == "-c"  # the import proof, last
    out = capsys.readouterr().out
    assert "installed from PyPI" in out


def test_voice_wheels_pypi_failure_falls_back_to_bundled(
        tmp_path, monkeypatch, capsys):
    # V36 (Nov 18, newest-first): PyPI is tried first; with no
    # network it fails, and the bundled wheels rescue the
    # install instead of the installer giving up with a pip
    # command.
    (tmp_path / "wheels" / "linux").mkdir(parents=True)
    (tmp_path / "wheels" / "linux" /
     "vosk-0.3.45-py3-none-manylinux_2_12_x86_64.whl").write_bytes(
         b"fake wheel")
    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 12, 0, "final", 0)))
    monkeypatch.setattr(
        installmod.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=1))
    calls = []
    state = {"offline": False}

    def fake_run(*a, **k):
        cmd = a[0]
        calls.append(cmd)
        if cmd[1] == "-m":
            if "--no-index" in cmd:
                state["offline"] = True
                return SimpleNamespace(returncode=0)
            return SimpleNamespace(returncode=1)  # no network
        return SimpleNamespace(
            returncode=0 if state["offline"] else 1)

    ok = installmod._install_voice_wheels(
        "python3", run=fake_run, base=tmp_path)
    assert ok is True
    # 7 PyPI attempts + whole-set probe + 7 one-each missing
    # probes + 1 offline install + whole-set probe.
    assert len(calls) == 17
    assert len([c for c in calls if "--no-index" in c]) == 1
    assert "from the bundled wheels" in capsys.readouterr().out


def test_voice_wheels_install_proven_by_import_not_pip(
        tmp_path, monkeypatch, capsys):
    # V36 (Nov 18): the person said yes to everything on V35
    # and the packages were still missing — pip saying the
    # install worked is not proof. Here pip succeeds every
    # time but the imports still fail: the installer must try
    # PyPI, then the bundled fallback, then say plainly which
    # packages still cannot be imported, and must NOT report
    # success.
    (tmp_path / "wheels" / "cp313-linux").mkdir(parents=True)
    (tmp_path / "wheels" / "cp313-linux" /
     "numpy-2.2.6-cp313-cp313-manylinux_2_17_x86_64.whl").write_bytes(
         b"fake wheel")
    (tmp_path / "wheels" / "linux").mkdir(parents=True)
    (tmp_path / "wheels" / "linux" /
     "vosk-0.3.45-py3-none-manylinux_2_12_x86_64.whl").write_bytes(
         b"fake wheel")
    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 13, 0, "final", 0)))
    monkeypatch.setattr(
        installmod.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=1))
    calls = []

    def fake_run(*a, **k):
        calls.append(a[0])
        if "-c" in a[0]:
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0)

    ok = installmod._install_voice_wheels(
        "python3", run=fake_run,
        base=tmp_path)
    assert ok is False
    # 7 PyPI installs + whole-set probe + 7 one-each missing
    # probes + 1 offline install + whole-set probe + 7
    # one-each probes for the final message + 1 PortAudio
    # probe (sounddevice is among the missing, so the installer
    # checks whether its system library is the cause).
    assert len(calls) == 25
    out = capsys.readouterr().out
    assert "still missing" in out
    assert "bundled wheels did not finish" in out
    assert "still missing: vosk, sounddevice, numpy, " \
        "onnxruntime, piper, pyttsx3, requests" in out
    assert "Voice packages installed" not in out


def test_voice_wheels_pypi_partial_names_the_missing_piece(
        tmp_path, monkeypatch, capsys):
    # V36: PyPI has no onnxruntime wheel for Python 3.15 yet —
    # the rest still install, the message names onnxruntime
    # and says why, and Wren is not left with nothing.
    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 15, 0, "final", 0)))
    monkeypatch.setattr(
        installmod.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=1))
    calls = []

    def fake_run(*a, **k):
        cmd = a[0]
        calls.append(cmd)
        if cmd[1] == "-m":
            return SimpleNamespace(
                returncode=1 if cmd[-1] == "onnxruntime" else 0)
        # An import probe: the whole-set probe fails while
        # onnxruntime is missing; a one-each probe fails only
        # for onnxruntime.
        if "import vosk, sounddevice" in cmd[2]:
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(
            returncode=1 if "onnxruntime" in cmd[2] else 0)

    ok = installmod._install_voice_wheels(
        "python3", run=fake_run,
        base=tmp_path)
    assert ok is False
    # 7 PyPI installs + whole-set probe + 7 one-each missing
    # probes + 7 one-each probes for the final message (no
    # bundled wheels for 3.15, so no fallback to try).
    assert len(calls) == 22
    out = capsys.readouterr().out
    assert "mostly installed" in out
    assert "still missing: onnxruntime" in out
    assert "no bundled wheels for Python 3.15" in out


def test_voice_wheels_sounddevice_portaudio_names_the_system_fix(
        tmp_path, monkeypatch, capsys):
    # V36 (Nov 18): pip installs sounddevice fine, but the
    # import still fails — the PortAudio system library is
    # missing, which pip cannot install. The installer must
    # say that plainly (with the system command) instead of
    # just repeating the pip command for sounddevice.
    (tmp_path / "wheels" / "linux").mkdir(parents=True)
    (tmp_path / "wheels" / "linux" /
     "vosk-0.3.45-py3-none-manylinux_2_12_x86_64.whl").write_bytes(
         b"fake wheel")
    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 12, 0, "final", 0)))
    monkeypatch.setattr(
        installmod.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=1))
    calls = []

    def fake_run(*a, **k):
        cmd = a[0]
        calls.append(cmd)
        if cmd[1] == "-m":
            return SimpleNamespace(returncode=0)
        if cmd[2] == "import sounddevice":
            return SimpleNamespace(
                returncode=1,
                stderr=b"OSError: PortAudio library not found\n")
        return SimpleNamespace(returncode=1, stderr=b"")

    ok = installmod._install_voice_wheels(
        "python3", run=fake_run, base=tmp_path)
    assert ok is False
    out = capsys.readouterr().out
    assert "PortAudio" in out
    assert "sudo apt install libportaudio2" in out


def test_voice_wheels_install_automatically_no_question(
        tmp_path, monkeypatch, capsys):
    # V36 (Nov 18): the voice packages install AUTOMATICALLY —
    # no question, no Enter to press, no way to say no by
    # accident. A tester on V35 never got them because the step
    # was ask-first with default No. Here ask itself is rigged
    # to explode if anything calls it: the install must finish
    # with no question at all.
    monkeypatch.setattr(sys, "version_info",
                        _FakeVersion((3, 14, 0, "final", 0)))
    monkeypatch.setattr(
        installmod.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=1))
    monkeypatch.setattr(
        installmod, "ask",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("the voice install asked a question")))
    calls = []
    ok = installmod._install_voice_wheels(
        "python3",
        run=lambda *a, **k: calls.append(a[0]) or
        SimpleNamespace(returncode=0),
        base=tmp_path)
    assert ok is True
    # Seven per-package PyPI installs, then the import proof.
    assert len(calls) == 8
    assert "Voice packages installed from PyPI" in capsys.readouterr().out


def test_wheels_dir_for_version_covers_314_and_315(tmp_path):
    # V36: the bundled-wheels folders exist for 3.14 and 3.15
    # now; a newer Python still gets None (PyPI fallback).
    assert installmod._wheels_dir_for_version(
        tmp_path, version=(3, 14)).name == "cp314-linux"
    assert installmod._wheels_dir_for_version(
        tmp_path, version=(3, 15)).name == "cp315-linux"
    assert installmod._wheels_dir_for_version(
        tmp_path, version=(3, 16)) is None


def test_future_python_warning_points_at_pypi_not_downgrade(capsys):
    # V36: nobody is told to go back to an old Python — the
    # warning points at the PyPI fallback instead.
    installmod._say_python_future_warning(version=(3, 15))
    out = capsys.readouterr().out
    assert "newer than the versions Wren was tested with" in out
    assert "PyPI" in out
    assert "install Python 3.12 or 3.13" not in out
    assert "go back to an old Python" in out
    installmod._say_python_future_warning(version=(3, 13))
    assert capsys.readouterr().out == ""


def test_installer_runner_uses_the_cached_probe(
        tmp_path, monkeypatch):
    # A5: _install_runner resolved the hardware probe itself
    # (from the argument, or by probing once) and must hand THAT
    # probe to recommend_runner — passing the raw argument
    # (None, as main() calls it) made recommend_runner probe
    # the hardware a second time.
    sentinel = {"has_avx2": True}
    seen = []
    monkeypatch.setattr(
        installmod.automod, "find_runner", lambda base: None)
    monkeypatch.setattr(
        installmod.automod, "find_gpt4all", lambda python=None: False)
    monkeypatch.setattr(
        installmod.automod, "install_runner",
        lambda base: (True, "Runner installed."))
    from tools import gen_slots as _gsmod
    monkeypatch.setattr(_gsmod, "probe_hardware",
                        lambda: sentinel)
    from tools import runner_choice as _rcmod
    monkeypatch.setattr(
        _rcmod, "recommend_runner",
        lambda probe=None: seen.append(probe) or ("llama", "test"))
    monkeypatch.setattr(_rcmod, "read_record", lambda base: None)
    assert installmod._install_runner(
        tmp_path, choose_fn=lambda rec: "llama", probe=None) is True
    assert seen == [sentinel], \
        "recommend_runner must get the resolved probe, not None"


def test_create_venv_failure_names_the_system_package(
        tmp_path, capsys):
    # A3: on Linux the venv package is a system package whose
    # name differs by distro — the message must say "the venv
    # package for your system" first, with the apt line as one
    # example, not as the only answer.
    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=1)

    venv = tmp_path / ".venv"
    assert installmod._create_venv(
        venv, run=fake_run, os_name="posix") is None
    out = capsys.readouterr().out
    assert "Could not make the .venv folder" in out
    assert "the venv package for your system" in out
    assert ("Debian/Ubuntu: sudo apt install python%d.%d-venv"
            % sys.version_info[:2]) in out


def test_create_venv_reuses_an_existing_venv(tmp_path, capsys):
    venv_py = tmp_path / ".venv" / "bin" / "python"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"fake")
    calls = []
    got = installmod._create_venv(
        tmp_path / ".venv",
        run=lambda *a, **k: calls.append(a) or
        SimpleNamespace(returncode=0),
        os_name="posix")
    assert got == venv_py
    assert calls == [], "an existing venv is never rebuilt"
    assert "already there" in capsys.readouterr().out


def test_eol_python_warning_names_the_date(capsys):
    # B7: Python 3.10 stopped getting security fixes on
    # 1 October 2026. The installer warns — and never blocks.
    installmod._say_python_eol_warning(version=(3, 10))
    out = capsys.readouterr().out
    assert "stopped getting security fixes on 1 October 2026" in out
    assert "Wren still installs and runs" in out


def test_eol_python_warning_silent_for_supported(capsys):
    installmod._say_python_eol_warning(version=(3, 12))
    assert capsys.readouterr().out == ""


def test_python_download_hint_windows_7_has_no_supported_python(
        monkeypatch):
    # B7: Windows 7 has no supported Python at all (3.8 was the
    # last, and it gets no security fixes) — "get 3.12" there
    # would be a lie.
    monkeypatch.setattr(os, "name", "nt")
    text = " ".join(
        installmod._python_download_hint(windows_version=(6, 1)))
    assert "Windows 7" in text
    assert "no supported Python exists" in text
    assert "3.12" not in text


def test_python_download_hint_windows_8_caps_at_311(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    text = " ".join(
        installmod._python_download_hint(windows_version=(6, 2)))
    assert "Python 3.11 is the newest" in text


def test_python_download_hint_modern_windows_says_312(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    text = " ".join(
        installmod._python_download_hint(windows_version=(10, 0)))
    assert "Python 3.12" in text


# ----------------------------------------------------------------
# Installer Chromium fetch during install (V36, Bunny Nov 18 ~18:05)
# ----------------------------------------------------------------

def _fake_chromium_exe(base):
    exe = (Path(base) / "vendor" / "ms-playwright" / "chromium-1254"
           / "chrome-linux" / "chrome")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"fake-chrome")
    return exe


def test_fetch_chromium_success_uses_vendor_path(tmp_path):
    calls = []
    msgs = []
    _fake_chromium_exe(tmp_path)
    def run(cmd, env):
        calls.append((cmd, env))
        return SimpleNamespace(returncode=0)
    ok = installmod._fetch_chromium(
        "py", tmp_path, run=run, say_fn=msgs.append)
    assert ok is True
    assert len(calls) == 1
    cmd, env = calls[0]
    assert cmd == ["py", "-m", "playwright", "install", "chromium"]
    assert env["PLAYWRIGHT_BROWSERS_PATH"] == str(
        tmp_path / "vendor" / "ms-playwright")
    assert any("Downloading Wren's own browser" in m for m in msgs)
    assert any("ready" in m for m in msgs)


def test_fetch_chromium_failed_download_says_plainly(tmp_path):
    msgs = []
    def run(cmd, env):
        return SimpleNamespace(returncode=1)
    ok = installmod._fetch_chromium(
        "py", tmp_path, run=run, say_fn=msgs.append)
    assert ok is False
    text = " ".join(msgs)
    assert "did not finish" in text
    assert "first time it is needed" in text
    assert "still fine" in text


def test_fetch_chromium_raised_run_says_plainly(tmp_path):
    msgs = []
    def run(cmd, env):
        raise FileNotFoundError("no playwright here")
    ok = installmod._fetch_chromium(
        "py", tmp_path, run=run, say_fn=msgs.append)
    assert ok is False
    text = " ".join(msgs)
    assert "did not finish" in text
    assert "first time it is needed" in text


def test_fetch_chromium_zero_exit_but_no_exe_is_not_ready(tmp_path):
    msgs = []
    def run(cmd, env):
        return SimpleNamespace(returncode=0)
    ok = installmod._fetch_chromium(
        "py", tmp_path, run=run, say_fn=msgs.append)
    assert ok is False
    text = " ".join(msgs)
    assert "not in vendor/ms-playwright" in text
    assert "first time it is needed" in text


def test_fetch_chromium_never_raises_on_broken_base():
    msgs = []
    ok = installmod._fetch_chromium(
        "py", "/nonexistent/base/xyz", run=lambda c, e: SimpleNamespace(returncode=0),
        say_fn=msgs.append)
    assert ok is False


def test_verify_sha256_unhashable_is_not_a_pass():
    # A hash that could not be computed is not a passed check:
    # the old except returned True, so an unverifiable file
    # landed as if it were verified.
    import hashlib
    content = b"e" * 100
    digest = hashlib.sha256(content).hexdigest()
    ok, _msg = automod._verify_sha256(content, digest, "test file")
    assert ok is True
    ok, msg = automod._verify_sha256(content, "0" * 64, "test file")
    assert ok is False
    assert "does not match" in msg
    ok, msg = automod._verify_sha256(None, digest, "test file")
    assert ok is False
    assert "could not be checked" in msg
    ok, _msg = automod._verify_sha256(content, "", "test file")
    assert ok is True
