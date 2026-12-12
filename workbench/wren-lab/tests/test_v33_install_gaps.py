"""V33 gaps 9, 15 and 18: the installer verifies what it
installs, and refuses plainly when the disk cannot hold it.

- Gap 9 (winget): tools/auto_install.py _install_runner_winget
  no longer takes winget's word for it — Wren measures the
  copied binary's size and SHA-256 itself and runs --version
  on it, records exactly what was checked, and fetches the
  winget package's published installer hash from its manifest
  when an opener is supplied.
- Gap 15 (disk space): tools/fetch_model.py download_model
  checks free space before downloading — the TitaNet download
  and the dependency-check auto-repair downloads come through
  here — and refuses plainly with needed vs free.
- Gap 18 (GPT4All hash pin): gpt4all 2.8.2 is installed from
  a wheel whose SHA-256 is pinned in code (verified from the
  PyPI JSON API, 2026-11-17). A download whose hash does not
  match is refused outright; a download that cannot be fetched
  falls back to plain pip, and the message says no checksum
  check happened.

Everything here is mocked — fake winget, fake opener, fake
subprocess — no network, no real downloads.
"""

import hashlib
import json
import sys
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
    """A stand-in for a urllib response: read(n) + close()."""

    def __init__(self, data=b"", status=200):
        self._data = data
        self._pos = 0
        self.status = status

    def read(self, n=-1):
        if n is None or n < 0:
            out = self._data[self._pos:]
            self._pos = len(self._data)
            return out
        out = self._data[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _make_executable(path, data=b"MZ fake binary"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    import os
    os.chmod(path, 0o755)
    return str(path)


# ----------------------------------------------------------------
# Gap 15: disk-space check in download_model
# ----------------------------------------------------------------

def test_download_model_refuses_when_disk_full(tmp_path, monkeypatch):
    calls = []

    def opener(req, timeout=None):
        calls.append(req)
        return FakeResponse(b"x" * 100)

    monkeypatch.setattr(fetchmod, "disk_free_bytes", lambda p: 0)
    ok, msg = fetchmod.download_model(
        tmp_path, opener=opener, expected_bytes=100,
        url="https://example.invalid/model.gguf",
        name="TestModel.gguf", background=False)
    assert ok is False
    assert "Not enough free disk space" in msg
    assert "needs" in msg and "free" in msg
    assert calls == [], "nothing may be downloaded when it cannot fit"
    assert not (tmp_path / "models" / "TestModel.gguf.part").exists()


def test_download_model_resume_only_needs_the_rest(tmp_path, monkeypatch):
    # A 1000-byte file with 800 already there only needs 200
    # more — the check is on the rest, not the whole file.
    monkeypatch.setattr(fetchmod, "DISK_MARGIN_BYTES", 0)
    models = tmp_path / "models"
    models.mkdir()
    (models / "TestModel.gguf.part").write_bytes(b"x" * 800)
    monkeypatch.setattr(fetchmod, "disk_free_bytes", lambda p: 150)
    ok, msg = fetchmod.download_model(
        tmp_path, opener=lambda r, timeout=None: FakeResponse(b"y" * 200),
        expected_bytes=1000, url="https://example.invalid/m.gguf",
        name="TestModel.gguf", background=False)
    assert ok is False
    assert "Not enough free disk space" in msg
    monkeypatch.setattr(fetchmod, "disk_free_bytes", lambda p: 250)
    ok, msg = fetchmod.download_model(
        tmp_path,
        opener=lambda r, timeout=None: FakeResponse(b"y" * 200, status=206),
        expected_bytes=1000, url="https://example.invalid/m.gguf",
        name="TestModel.gguf", background=False)
    assert ok is True, msg
    assert (models / "TestModel.gguf").read_bytes() == b"x" * 800 + b"y" * 200


def test_download_model_disk_unknown_does_not_block(tmp_path, monkeypatch):
    monkeypatch.setattr(fetchmod, "disk_free_bytes", lambda p: None)
    ok, msg = fetchmod.download_model(
        tmp_path, opener=lambda r, timeout=None: FakeResponse(b"z" * 50),
        expected_bytes=50, url="https://example.invalid/m.gguf",
        name="TestModel.gguf", background=False)
    assert ok is True, msg


# ----------------------------------------------------------------
# Gap 9: winget verification
# ----------------------------------------------------------------

MANIFEST_HASH = "a" * 64


def _manifest_opener(req, timeout=None):
    url = req if isinstance(req, str) else req.full_url
    if "winget-pkgs/contents/manifests/g/ggml/llamacpp" in url \
            and url.endswith("llamacpp"):
        return FakeResponse(json.dumps([
            {"type": "dir", "name": "b12359"}]).encode())
    if "manifests/g/ggml/llamacpp/b12359" in url:
        return FakeResponse(json.dumps([
            {"type": "file",
             "name": "ggml.llamacpp.installer.yaml",
             "download_url":
                 "https://raw.githubusercontent.com/x/installer.yaml"}]).encode())
    if "raw.githubusercontent.com" in url:
        return FakeResponse(
            ("PackageIdentifier: ggml-org.llama.cpp\n"
             "InstallerSha256: %s\n" % MANIFEST_HASH).encode())
    raise AssertionError("unexpected manifest URL: %s" % url)


def test_winget_published_hash_is_read_from_the_manifest():
    assert automod._winget_published_hash(_manifest_opener) \
        == MANIFEST_HASH


def test_winget_published_hash_none_when_network_dead():
    def dead(req, timeout=None):
        raise ConnectionError("no network")

    assert automod._winget_published_hash(dead) is None


def test_winget_published_hash_none_when_no_installer_yaml():
    def opener(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("llama.cpp"):
            return FakeResponse(json.dumps([
                {"type": "dir", "name": "1.2.3"}]).encode())
        return FakeResponse(json.dumps([
            {"type": "file", "name": "something.else.yaml",
             "download_url": "https://example.invalid/x"}]).encode())

    assert automod._winget_published_hash(opener) is None


def test_verify_winget_binary_measures_sha_and_smoke(tmp_path):
    binary = _make_executable(tmp_path / "llama.exe", b"MZ fake binary")
    ok, reason, detail = automod._verify_winget_binary(
        binary, run=lambda *a, **k: SimpleNamespace(returncode=0))
    assert ok is True, reason
    assert detail["size_bytes"] == len(b"MZ fake binary")
    assert detail["sha256"] == _sha256(b"MZ fake binary")


def test_verify_winget_binary_smoke_failure_refuses(tmp_path):
    binary = _make_executable(tmp_path / "llama.exe")
    ok, reason, _detail = automod._verify_winget_binary(
        binary,
        run=lambda *a, **k: SimpleNamespace(
            returncode=1, stderr=b"cannot run here"))
    assert ok is False
    assert "will not run" in reason


def test_verify_winget_binary_empty_file_refuses(tmp_path):
    binary = _make_executable(tmp_path / "llama.exe", b"")
    ok, reason, _detail = automod._verify_winget_binary(
        binary, run=lambda *a, **k: SimpleNamespace(returncode=0))
    assert ok is False
    assert "empty" in reason


def test_install_runner_winget_records_sha_and_verification(
        tmp_path, monkeypatch):
    installed = _make_executable(
        tmp_path / "winget-pkgs" / "llama.exe")

    def fake_which(name):
        if name == "winget":
            return r"C:\Windows\System32\winget.exe"
        if name in ("llama.exe", "llama"):
            return installed
        return None

    monkeypatch.setattr(automod.shutil, "which", fake_which)
    ok, msg, info = automod._install_runner_winget(
        tmp_path,
        run=lambda *a, **k: SimpleNamespace(returncode=0),
        opener=_manifest_opener)
    assert ok is True, msg
    assert info["verified"] == "winget"  # the source, unchanged
    assert info["sha256"] == _sha256(b"MZ fake binary")
    assert info["size_bytes"] == len(b"MZ fake binary")
    assert info["winget_installer_sha256"] == MANIFEST_HASH
    assert "answered --version" in info["verification"]
    assert "SHA-256" in info["verification"]
    dest = tmp_path / "bin" / "llama.exe"
    assert dest.exists()
    assert dest.read_bytes() == b"MZ fake binary"


def test_install_runner_winget_smoke_failure_is_plain(
        tmp_path, monkeypatch):
    installed = _make_executable(
        tmp_path / "winget-pkgs" / "llama.exe")

    def fake_which(name):
        if name == "winget":
            return r"C:\Windows\System32\winget.exe"
        if name in ("llama.exe", "llama"):
            return installed
        return None

    def fake_run(cmd, **kwargs):
        if cmd and cmd[0] == "winget":
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(returncode=1, stderr=b"bad cpu")

    monkeypatch.setattr(automod.shutil, "which", fake_which)
    ok, msg, info = automod._install_runner_winget(
        tmp_path, run=fake_run)
    assert ok is False
    assert "winget installed" in msg
    assert "will not run" in msg
    assert info == {}


# ----------------------------------------------------------------
# Gap 18: GPT4All hash pin
# ----------------------------------------------------------------

def test_gpt4all_pinned_wheels_are_real_hashes():
    # The pin itself: three wheels, each with a full 64-hex
    # SHA-256 and a plausible size, as published by PyPI.
    assert set(automod.GPT4ALL_WHEELS) == {
        "win_amd64", "manylinux_x86_64", "macos"}
    for key, (filename, url, size, sha256) in \
            automod.GPT4ALL_WHEELS.items():
        assert filename.startswith("gpt4all-2.8.2-")
        assert filename.endswith(".whl")
        assert url.startswith("https://files.pythonhosted.org/")
        assert url.endswith(filename)
        assert size > 1_000_000
        assert len(sha256) == 64
        assert all(c in "0123456789abcdef" for c in sha256)


def test_fetch_verified_wheel_ok(tmp_path):
    data = b"fake wheel bytes"
    spec = ("gpt4all-2.8.2-py3-none-win_amd64.whl",
            "https://example.invalid/gpt4all.whl",
            len(data), _sha256(data))
    path, err = automod._fetch_verified_wheel(
        lambda req, timeout=None: FakeResponse(data), spec, tmp_path)
    assert err is None
    assert path is not None
    assert Path(path).read_bytes() == data


def test_fetch_verified_wheel_mismatch_refused_and_deleted(tmp_path):
    data = b"fake wheel bytes"
    spec = ("gpt4all-2.8.2-py3-none-win_amd64.whl",
            "https://example.invalid/gpt4all.whl",
            len(data), "b" * 64)
    path, err = automod._fetch_verified_wheel(
        lambda req, timeout=None: FakeResponse(data), spec, tmp_path)
    assert path is None
    assert err == "mismatch"
    assert not (tmp_path / spec[0]).exists()


def test_fetch_verified_wheel_wrong_size_refused(tmp_path):
    data = b"fake wheel bytes"
    spec = ("gpt4all-2.8.2-py3-none-win_amd64.whl",
            "https://example.invalid/gpt4all.whl",
            len(data) + 10, _sha256(data))
    path, err = automod._fetch_verified_wheel(
        lambda req, timeout=None: FakeResponse(data), spec, tmp_path)
    assert path is None
    assert err == "mismatch"


def test_fetch_verified_wheel_download_failure(tmp_path):
    def dead(req, timeout=None):
        raise ConnectionError("no network")

    spec = ("gpt4all-2.8.2-py3-none-win_amd64.whl",
            "https://example.invalid/gpt4all.whl", 10, "c" * 64)
    path, err = automod._fetch_verified_wheel(dead, spec, tmp_path)
    assert path is None
    assert err == "download"


def _gpt4all_run_factory():
    """A fake subprocess.run for install_gpt4all: the import
    check fails until pip has "installed" it; pip records its
    command and succeeds."""
    state = {"installed": False, "pip_cmds": []}

    def fake_run(cmd, **kwargs):
        if cmd and "import gpt4all" in " ".join(str(c) for c in cmd):
            return SimpleNamespace(
                returncode=0 if state["installed"] else 1)
        if cmd and "pip" in [str(c) for c in cmd]:
            state["pip_cmds"].append(list(cmd))
            state["installed"] = True
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(returncode=0)

    return state, fake_run


def test_install_gpt4all_installs_the_verified_wheel(
        tmp_path, monkeypatch):
    data = b"fake wheel bytes"
    spec = ("gpt4all-2.8.2-py3-none-win_amd64.whl",
            "https://example.invalid/gpt4all.whl",
            len(data), _sha256(data))
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: True)
    state, fake_run = _gpt4all_run_factory()
    ok, msg = automod.install_gpt4all(
        tmp_path, python=sys.executable, run=fake_run,
        opener=lambda req, timeout=None: FakeResponse(data),
        wheel_spec=spec)
    assert ok is True, msg
    assert len(state["pip_cmds"]) == 1
    assert state["pip_cmds"][0][-1].endswith(".whl")
    assert "gpt4all==2.8.2" not in state["pip_cmds"][0]
    assert "checksum" in msg


def test_install_gpt4all_mismatch_refuses_without_installing(
        tmp_path, monkeypatch):
    data = b"fake wheel bytes"
    spec = ("gpt4all-2.8.2-py3-none-win_amd64.whl",
            "https://example.invalid/gpt4all.whl",
            len(data), "b" * 64)
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: True)
    state, fake_run = _gpt4all_run_factory()
    ok, msg = automod.install_gpt4all(
        tmp_path, python=sys.executable, run=fake_run,
        opener=lambda req, timeout=None: FakeResponse(data),
        wheel_spec=spec)
    assert ok is False
    assert "did not match" in msg
    assert "checksum" in msg
    assert state["pip_cmds"] == [], "a bad hash installs nothing"


def test_install_gpt4all_no_network_falls_back_plainly(
        tmp_path, monkeypatch):
    data = b"fake wheel bytes"
    spec = ("gpt4all-2.8.2-py3-none-win_amd64.whl",
            "https://example.invalid/gpt4all.whl",
            len(data), _sha256(data))
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: True)

    def dead(req, timeout=None):
        raise ConnectionError("no network")

    state, fake_run = _gpt4all_run_factory()
    ok, msg = automod.install_gpt4all(
        tmp_path, python=sys.executable, run=fake_run,
        opener=dead, wheel_spec=spec)
    assert ok is True, msg
    assert len(state["pip_cmds"]) == 1
    assert "gpt4all==2.8.2" in state["pip_cmds"][0]
    assert "without a checksum check" in msg


def test_install_gpt4all_disk_full_refuses_plainly(
        tmp_path, monkeypatch):
    data = b"fake wheel bytes"
    spec = ("gpt4all-2.8.2-py3-none-win_amd64.whl",
            "https://example.invalid/gpt4all.whl",
            len(data), _sha256(data))
    monkeypatch.setattr(automod, "enough_disk", lambda *a, **k: False)
    state, fake_run = _gpt4all_run_factory()
    ok, msg = automod.install_gpt4all(
        tmp_path, python=sys.executable, run=fake_run,
        opener=lambda req, timeout=None: FakeResponse(data),
        wheel_spec=spec)
    assert ok is False
    assert "Not enough free disk space" in msg
    assert state["pip_cmds"] == []
