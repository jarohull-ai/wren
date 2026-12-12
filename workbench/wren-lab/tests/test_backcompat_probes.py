"""Back-compat probe tests (deep thorough testing, Nov 16).

Wren must run — or refuse plainly — on machines 15 years old and
15 years new: 32-bit, ARM64, a CPU without even SSSE3, old Windows
7/8 (and old TLS), old Linux glibc, no internet, and a ZIP install
that needs no admin. Every probe fakes the old environment and
asserts the message names the problem AND what to do. Anything
that cannot be faked here is named in the phase log, not silently
skipped.
"""

import json
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

import install as installmod
from tools import auto_install as automod
from tools import fetch_model as fetchmod
from tools import runner_choice as rcmod


BASE = Path(__file__).resolve().parent.parent


# ----------------------------------------------------------------
# 32-bit: a plain refusal, never a crash, never a hollow choice
# ----------------------------------------------------------------

def _no_runner_installed(monkeypatch):
    monkeypatch.setattr(automod, "find_runner", lambda base: None)
    monkeypatch.setattr(automod, "find_gpt4all", lambda python=None: False)
    monkeypatch.setattr(rcmod, "read_record", lambda base: None)


def test_32bit_installer_refusal_is_plain(tmp_path, monkeypatch, capsys):
    real_read = rcmod.read_record
    _no_runner_installed(monkeypatch)
    assert installmod._install_runner(
        tmp_path, choose_fn=lambda rec: "llama",
        probe={"is_32bit": True}) is False
    out = capsys.readouterr().out
    assert "32-bit" in out
    assert "install 64-bit Python 3.12" in out
    assert "Wren itself still works" in out
    rec = real_read(tmp_path)
    assert rec is not None and rec.get("runner") is None
    assert rec.get("installed") == "no runner possible"


def test_32bit_recommendation_is_none():
    runner, why = rcmod.recommend_runner({"is_32bit": True})
    assert runner is None
    assert "32-bit" in why
    assert "Wren itself still works" in why


def test_32bit_cpu_zip_refusal_is_plain(tmp_path, monkeypatch):
    # The ZIP path refuses a 32-bit machine before any download.
    monkeypatch.setattr(automod, "cpu_arch", lambda: None)
    monkeypatch.setattr(
        "tools.gen_slots.is_32bit_machine", lambda: True)
    ok, msg, _info = automod._install_runner_zip(
        tmp_path, opener=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("must not download")))
    assert ok is False
    assert "32-bit" in msg
    assert "Wren itself still works" in msg


# ----------------------------------------------------------------
# SSSE3 floor: a CPU from before ~2006 cannot run either runner
# ----------------------------------------------------------------

def test_ssse3_floor_refusal_is_plain(tmp_path, monkeypatch, capsys):
    _no_runner_installed(monkeypatch)
    assert installmod._install_runner(
        tmp_path, choose_fn=lambda rec: "llama",
        probe={"has_avx2": False, "has_ssse3": False}) is False
    out = capsys.readouterr().out
    assert "no SSSE3" in out
    assert "newer computer" in out
    assert "Wren itself still works" in out


def test_ssse3_floor_recommendation_is_none():
    runner, why = rcmod.recommend_runner({"has_ssse3": False})
    assert runner is None
    assert "no SSSE3" in why


# ----------------------------------------------------------------
# ARM64: Apple Silicon and ARM64 Linux both take llama
# ----------------------------------------------------------------

def test_arm64_mac_recommends_llama():
    runner, why = rcmod.recommend_runner(
        {"machine": "arm64", "system": "Darwin"})
    assert runner == "llama"
    assert "Apple Silicon" in why
    assert "Metal" in why


def test_arm64_linux_recommends_llama():
    runner, why = rcmod.recommend_runner(
        {"machine": "aarch64", "system": "Linux"})
    assert runner == "llama"
    assert "ARM64" in why


# ----------------------------------------------------------------
# Runner smoke test: a binary that cannot run here fails at
# install, plainly — never later, when the brain is first used
# ----------------------------------------------------------------

def test_smoke_test_runner_ok():
    ok, why = automod._smoke_test_runner(
        "/fake/llama-server",
        run=lambda cmd, **k: SimpleNamespace(returncode=0))
    assert ok is True and why == ""


def test_smoke_test_runner_glibc_names_the_fix():
    err = b"./llama-server: /lib/x86_64-linux-gnu/libc.so.6: " \
          b"version `GLIBC_2.34' not found\n"
    ok, why = automod._smoke_test_runner(
        "/fake/llama-server",
        run=lambda cmd, **k: SimpleNamespace(returncode=1, stderr=err))
    assert ok is False
    assert "system libraries are too old" in why
    assert "glibc" in why.lower()


def test_smoke_test_runner_illegal_instruction_names_the_cpu():
    ok, why = automod._smoke_test_runner(
        "/fake/llama-server",
        run=lambda cmd, **k: SimpleNamespace(
            returncode=132, stderr=b"Illegal instruction\n"))
    assert ok is False
    assert "does not have the instructions it needs" in why


def test_smoke_test_runner_missing_binary_is_plain():
    ok, why = automod._smoke_test_runner(
        "/fake/llama-server",
        run=lambda cmd, **k: (_ for _ in ()).throw(
            FileNotFoundError("no such file")))
    assert ok is False
    assert "could not be started" in why


def test_runner_source_glibc_build_failure_names_gpt4all(tmp_path):
    # Old Linux: the build itself fails on glibc — the message
    # names the old libraries AND the GPT4All alternative.
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "install_runner.sh").write_text("#!/bin/sh\n")
    err = b"error: /lib/libc.so.6: version `GLIBC_2.38' not found\n"
    ok, msg = automod._install_runner_source(
        tmp_path,
        run=lambda cmd, **k: SimpleNamespace(returncode=1, stderr=err))
    assert ok is False
    assert "glibc" in msg.lower()
    assert "GPT4All" in msg
    assert "Wren still works" in msg


# ----------------------------------------------------------------
# Nightly tag: v1.0.0 carries no binaries, only nightly-tag.txt
# ----------------------------------------------------------------

class _TagResponse:
    """A urllib response stand-in: read() + context manager."""

    def __init__(self, data=b""):
        self._data = data

    def read(self, n=-1):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _tag_opener(body=None, exc=None):
    def opener(req, **kwargs):
        if exc is not None:
            raise exc
        return _TagResponse(body)
    return opener


def test_nightly_tag_valid():
    assert automod._nightly_tag(
        _tag_opener(b"b12448\n")) == "b12448"


def test_nightly_tag_versioned_release_is_refused():
    # v1.0.0 is not a nightly — it carries no binaries, so it
    # must never be trusted as a build tag.
    assert automod._nightly_tag(_tag_opener(b"v1.0.0\n")) is None


def test_nightly_tag_garbage_is_refused():
    assert automod._nightly_tag(_tag_opener(b"latest\n")) is None
    assert automod._nightly_tag(_tag_opener(b"")) is None


def test_nightly_tag_network_failure_is_none():
    assert automod._nightly_tag(_tag_opener(exc=urllib.error.URLError(
        "Name or service not known"))) is None


# ----------------------------------------------------------------
# Future Python: warn, never block
# ----------------------------------------------------------------

def test_future_python_warning_names_the_version(capsys):
    # V33: 3.13 is a tested version now, so the warning fires
    # for the next untested one (3.14 here).
    installmod._say_python_future_warning(version=(3, 14))
    out = capsys.readouterr().out
    assert "Python 3.14" in out
    assert "newer than the versions Wren was tested with" in out
    assert "install carries on" in out


def test_future_python_warning_silent_for_tested(capsys):
    installmod._say_python_future_warning(version=(3, 12))
    assert capsys.readouterr().out == ""


# ----------------------------------------------------------------
# Install path: a long Windows path warns; spaces never do
# ----------------------------------------------------------------

def test_install_path_long_windows_path_warns(capsys):
    long_base = Path("C:\\" + "x" * 190)
    installmod._check_install_path(long_base, os_name="nt")
    out = capsys.readouterr().out
    assert "long path" in out
    assert "shorter path" in out
    assert "C:\\Wren" in out


def test_install_path_short_windows_path_is_silent(capsys):
    installmod._check_install_path(Path("C:\\Wren"), os_name="nt")
    assert capsys.readouterr().out == ""


def test_install_path_long_linux_path_is_silent(capsys):
    # Linux has no 260-character path limit: no warning.
    installmod._check_install_path(
        Path("/home/user/" + "x" * 190), os_name="posix")
    assert capsys.readouterr().out == ""


# ----------------------------------------------------------------
# No internet / old TLS: downloads fail plainly, never with a
# bare traceback, and the install carries on
# ----------------------------------------------------------------

def test_model_download_no_internet_is_plain(tmp_path):
    def dead_opener(req, **kwargs):
        raise urllib.error.URLError("Name or service not known")

    ok, msg = fetchmod.download_model(
        tmp_path, opener=dead_opener, expected_bytes=100,
        url="https://example.invalid/model.gguf",
        name="TestModel.gguf", background=False)
    assert ok is False
    assert "did not start" in msg
    assert "Check the internet connection" in msg
    assert "download it by hand" in msg


def test_runner_zip_no_internet_is_plain(tmp_path):
    # The API list is down and the pinned tag's direct URL
    # cannot be reached either: the message names the
    # connection AND the hand path — and nothing was installed,
    # because nothing could be reached. (V32: the list failing
    # no longer stops the install by itself — the pinned tag's
    # URL is tried first, so the failure lands at the download.)
    def dead_opener(req, **kwargs):
        raise urllib.error.URLError("Name or service not known")

    ok, msg, _info = automod._install_runner_zip(tmp_path, opener=dead_opener)
    assert ok is False
    assert "Could not download the llama.cpp package" in msg
    assert "Check the internet connection" in msg
    assert "Get one by hand" in msg


def test_releases_list_old_tls_failure_is_none():
    # Old TLS (or any transport failure) reads as "cannot be
    # listed", never a crash.
    def dead_opener(req, **kwargs):
        raise urllib.error.URLError(
            "[SSL: TLSV1_ALERT_PROTOCOL_VERSION]")

    assert automod._github_releases(dead_opener) is None


# ----------------------------------------------------------------
# Admin-free ZIP path: nothing in the install needs admin, and
# a missing Python is a plain message, not a crash
# ----------------------------------------------------------------

def test_launch_scripts_need_no_admin():
    for name in ("install-wren.bat", "install-wren.sh"):
        text = (BASE / name).read_text(encoding="utf-8")
        assert "runas" not in text.lower()
        assert "sudo" not in text.lower()
        assert "Administrator" not in text


def test_launch_scripts_name_missing_python_plainly():
    bat = (BASE / "install-wren.bat").read_text(encoding="utf-8")
    assert "Python is not installed" in bat
    assert "python.org/downloads" in bat
    sh = (BASE / "install-wren.sh").read_text(encoding="utf-8")
    assert "Python is not installed" in sh
    assert "python.org/downloads" in sh


def test_install_readme_names_the_manual_way():
    readme = BASE / "INSTALL-README.md"
    assert readme.is_file()
    text = readme.read_text(encoding="utf-8")
    assert "manual" in text.lower()
    assert ".venv" in text
