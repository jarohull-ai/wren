"""V32 tests: the brain-never-loads fix, second round (Bunny,
Nov 17 ~01:35 CST — "Build them all into V32").

The tester's machine failed to load the 3B then the 8B, both
llama-server exit 1, and V31's header check could not tell a
good file from a damaged one inside the weights. V32 adds:
the fingerprint (SHA-256) + tail check, the pinned nightly
runner, the DLLs beside the binary, a real load smoke test,
no-AVX2 hard refusal, the split missing-DLL diagnosis, the
Visual C++ runtime check, the device/RAM log line, the orphan
scan, GPT4All file validation, picker validation through the
launch verdict, the Defender wording — plus the dependency
requirement (every piece Wren needs is bundled or
auto-downloaded AND verified) and the two RAM-sweep fixes
(route() uses the launch verdict, not a size floor; the
Models-tab total counts a shared file once).

Real model files are used where the test needs a real file
(skipped when they are not on disk); everything else uses
tests/fake_gguf.py valid fakes with the fingerprint pin off
(the fakes are not the official files).
"""

import hashlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_gguf import FAKE_SIZES, make_fake_gguf

from tools import auto_install as automod
from tools import brain, dependency_check, fetch_model, model_picker
from tools import music_gen, image_gen, runner, runner_choice, slots


@pytest.fixture(autouse=True)
def _unpin_model_hashes():
    """Most tests here use fakes: the fingerprint pin is off
    unless the test itself pins it."""
    with mock.patch.dict(runner.KNOWN_MODEL_SHA256, {}, clear=True):
        yield


@pytest.fixture()
def _tmp_hash_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "_HASH_CACHE_PATH",
                        str(tmp_path / "hashes.json"))
    return tmp_path


def _real_model(name):
    p = BASE / "models" / name
    return p if p.is_file() else None


# ----------------------------------------------------------------
# 1. The fingerprint (SHA-256) + tail check
# ----------------------------------------------------------------

def test_pinned_hashes_match_the_real_files():
    # The pins themselves: the real files on disk hash to
    # exactly the pinned values (verified Nov 17 2026 against
    # Hugging Face's LFS records AND these files). Skipped
    # when the files are not on disk; the cache makes this
    # fast after the first hash.
    for name in ("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                 "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
                 "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
                 "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
                 "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf",
                 "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"):
        real = _real_model(name)
        if real is None:
            pytest.skip("no real model files on disk")
        ok, problem = runner.verify_model_hash(real)
        assert ok is True, (name, problem)


def test_fetch_model_hash_matches_the_runner_pin():
    # V40.10: the starter is the Qwen 4B, pinned here by the
    # SHA-256 verified Dec 8 2026 against the on-disk copy.
    # The runner's own pin for the 4B lands with the
    # coordinator's runner.py update — until then the runner
    # table has no 4B entry, so agreement is checked only when
    # the pin exists, and the fetch_model pin is asserted
    # exactly either way.
    assert fetch_model.MODEL_SHA256 == (
        "423f10b6ec2d99c3378143d7cd3b80eb4887b3ed9210310"
        "3ac59173b404f4f7c")
    assert fetch_model.MODEL_NAME == (
        "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf")
    assert fetch_model.MODEL_BYTES == 2707514688
    runner_pin = runner.KNOWN_MODEL_SHA256.get(fetch_model.MODEL_NAME)
    if runner_pin is not None:
        assert runner_pin == fetch_model.MODEL_SHA256


def test_tampered_weights_are_refused(tmp_path, _tmp_hash_cache):
    # A file with a sound header and the right size, but one
    # flipped byte in the weights: the fingerprint catches it,
    # and the message names the download link. The fake is
    # small (1 MB): the fingerprint logic is the same, and a
    # full-size copy would waste disk.
    fake = make_fake_gguf(
        tmp_path / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
        size_bytes=1024 * 1024, params=1_000_000)
    digest = hashlib.sha256(fake.read_bytes()).hexdigest()
    with mock.patch.dict(
            runner.KNOWN_MODEL_SHA256,
            {"Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": digest}):
        assert runner.check_model_file(fake) is None
        with open(fake, "r+b") as f:
            f.seek(-1, 2)
            last = f.read(1)
            f.seek(-1, 2)
            f.write(bytes([last[0] ^ 0xFF]))
        msg = runner.check_model_file(fake)
        assert msg is not None
        assert "does not match the official file" in msg
        assert "huggingface.co/bartowski/Dolphin3.0-Llama3.2-1B-GGUF" in msg


def test_wrong_size_pinned_file_is_refused_by_its_hash(
        tmp_path, _tmp_hash_cache):
    # A pinned file with the wrong size is refused, not warned
    # about: here the tail check fires first (the header lists
    # more tensor data than the cut file holds), and the
    # refusal names the download link. The fingerprint refusal
    # itself is covered by test_tampered_weights_are_refused.
    fake = make_fake_gguf(
        tmp_path / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
        size_bytes=1024 * 1024, params=1_000_000)
    digest = hashlib.sha256(fake.read_bytes()).hexdigest()
    with mock.patch.dict(
            runner.KNOWN_MODEL_SHA256,
            {"Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": digest}):
        with open(fake, "r+b") as f:
            f.truncate(fake.stat().st_size // 2)
        msg = runner.check_model_file(fake)
        assert msg is not None
        assert "huggingface.co/bartowski/Dolphin3.0-Llama3.2-1B-GGUF" in msg


def test_tail_check_refuses_a_cut_file(tmp_path):
    # A valid header whose last tensor's data runs past the end
    # of the file: the download stopped part-way.
    model = tmp_path / "SomeOtherModel.gguf"
    make_fake_gguf(model, size_bytes=1024 * 1024, params=1_000_000)
    # Cut the file inside the tensor data (the header claims
    # 1,000,000 Q4_K elements = ~563 KB of data).
    with open(model, "r+b") as f:
        f.truncate(200 * 1024)
    msg = runner.check_model_file(model)
    assert msg is not None
    assert "runs past the end of the file" in msg


def test_hash_cache_is_used_on_the_second_check(
        tmp_path, _tmp_hash_cache):
    fake = make_fake_gguf(tmp_path / "SomeOtherModel.gguf")
    digest = hashlib.sha256(fake.read_bytes()).hexdigest()
    with mock.patch.dict(
            runner.KNOWN_MODEL_SHA256,
            {"SomeOtherModel.gguf": digest}):
        assert runner.verify_model_hash(fake) == (True, None)
        cache = json.loads(
            (tmp_path / "hashes.json").read_text())
        assert str(fake) in cache or any(
            str(fake) in k for k in cache)
        # A second check hits the cache: same verdict, no
        # re-hash needed.
        assert runner.verify_model_hash(fake) == (True, None)


# ----------------------------------------------------------------
# 2. The pinned nightly runner + the DLLs beside the binary
# ----------------------------------------------------------------

def test_windows_nightly_tag_is_pinned():
    assert automod.PINNED_WINDOWS_NIGHTLY_TAG == "b12359"


def test_pick_cpu_zip_prefers_the_pinned_release():
    pin = automod.PINNED_WINDOWS_NIGHTLY_TAG
    releases = [
        {"tag_name": "b9999",
         "assets": [{"name": "llama-b9999-bin-win-cpu-x64.zip",
                     "browser_download_url":
                         "https://example.invalid/new.zip",
                     "size": 10}]},
        {"tag_name": pin,
         "assets": [{"name": "llama-%s-bin-win-cpu-x64.zip" % pin,
                     "browser_download_url":
                         "https://example.invalid/pinned.zip",
                     "size": 20,
                     "digest": "sha256:" + "a" * 64}]},
    ]
    picked = automod._pick_cpu_zip(releases, "x64")
    assert picked is not None
    assert picked[0] == "https://example.invalid/pinned.zip"
    assert picked[3] == pin
    assert picked[2] == "a" * 64


def test_pick_cpu_zip_returns_none_without_the_pinned_release():
    releases = [
        {"tag_name": "b9999",
         "assets": [{"name": "llama-b9999-bin-win-cpu-x64.zip",
                     "browser_download_url":
                         "https://example.invalid/new.zip",
                     "size": 10}]},
    ]
    assert automod._pick_cpu_zip(releases, "x64") is None


def _real_nightly_zip():
    p = Path("/home/hatch/workspace/llama-b12359-bin-win-cpu-x64.zip")
    return p if p.is_file() else None


def test_real_nightly_zip_extracts_the_dlls(tmp_path, monkeypatch):
    # The real b12359 ZIP (downloaded Nov 17 2026): the binary
    # AND its library files land in bin/. Skipped when the ZIP
    # is not on disk.
    real_zip = _real_nightly_zip()
    if real_zip is None:
        pytest.skip("no real nightly ZIP on disk")
    zip_bytes = real_zip.read_bytes()
    digest = hashlib.sha256(zip_bytes).hexdigest()
    pin = automod.PINNED_WINDOWS_NIGHTLY_TAG

    class Resp:
        def __init__(self, data):
            self._data = data
            self.status = 200

        def read(self, n=-1):
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    releases = [{"tag_name": pin,
                 "assets": [{"name":
                             "llama-%s-bin-win-cpu-x64.zip" % pin,
                             "browser_download_url":
                                 "https://example.invalid/cpu.zip",
                             "size": len(zip_bytes),
                             "digest": "sha256:" + digest}]}]

    def opener(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if "api.github.com" in url:
            return Resp(json.dumps(releases).encode())
        return Resp(zip_bytes)

    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    ok, msg, info = automod._install_runner_zip(
        tmp_path, opener=opener)
    assert ok is True, msg
    assert info["verified"] is True
    assert info["tag"] == pin
    bin_dir = tmp_path / "bin"
    assert (bin_dir / "llama-server.exe").is_file() or \
        (bin_dir / "llama.exe").is_file()
    dlls = sorted(p.name for p in bin_dir.glob("*.dll"))
    assert "ggml.dll" in dlls
    assert "llama.dll" in dlls
    assert "libomp.dll" in dlls
    assert info["dlls"] == len(dlls)
    assert len(dlls) >= 5


def test_winget_copy_brings_the_dlls(tmp_path, monkeypatch):
    pkg = tmp_path / "winget-pkgs"
    pkg.mkdir()
    (pkg / "llama-server.exe").write_bytes(b"MZ fake server")
    (pkg / "ggml.dll").write_bytes(b"fake ggml")
    (pkg / "llama.dll").write_bytes(b"fake llama")
    (pkg / "notes.txt").write_bytes(b"not a library")

    def fake_which(name):
        if name == "winget":
            return r"C:\Windows\System32\winget.exe"
        if name in ("llama-server.exe", "llama.exe",
                    "llama-server", "llama"):
            return str(pkg / "llama-server.exe")
        return None

    monkeypatch.setattr(automod.shutil, "which", fake_which)
    ok, msg, info = automod._install_runner_winget(
        tmp_path,
        run=lambda *a, **k: SimpleNamespace(returncode=0))
    assert ok is True, msg
    assert (tmp_path / "bin" / "llama-server.exe").is_file()
    assert (tmp_path / "bin" / "ggml.dll").is_file()
    assert (tmp_path / "bin" / "llama.dll").is_file()
    assert not (tmp_path / "bin" / "notes.txt").exists()
    assert info["dlls"] == 2
    assert info["verified"] == "winget"


def test_install_runner_sh_pins_the_v080_commit():
    text = (BASE / "tools" / "install_runner.sh").read_text()
    assert "8642541b255bfb5dc39cd351a178be09013a55d6" in text
    assert "EXPECTED_COMMIT" in text


# ----------------------------------------------------------------
# 3. The real load smoke test + re-validation
# ----------------------------------------------------------------

def test_smoke_load_runner_uses_the_real_server(tmp_path):
    # A fake start/stop pair: the load test starts the server
    # with the model at a small context and stops it again.
    model = make_fake_gguf(tmp_path / "SomeOtherModel.gguf")
    calls = {}

    def fake_start(path, context, server=None, device=None,
                   **kwargs):
        calls["start"] = (path, context, server, device)
        return {"ok": True, "handle": {"port": 1},
                "port": 1, "server": str(tmp_path / "llama-server"),
                "device": device or "cpu"}

    def fake_stop(handle):
        calls["stop"] = handle

    ok, reason = automod._smoke_load_runner(
        tmp_path / "llama-server", model,
        start_server_fn=fake_start, stop_server_fn=fake_stop)
    assert ok is True, reason
    assert calls["start"][1] == 512
    assert calls["start"][0] == str(model)
    assert "stop" in calls


def test_smoke_load_runner_refuses_a_fallback(tmp_path):
    # The GPU binary did not take the model (it fell back to
    # the CPU): the load test fails, so the GPU binary is not
    # recorded as proven.
    model = make_fake_gguf(tmp_path / "SomeOtherModel.gguf")

    def fake_start(path, context, server=None, device=None,
                   **kwargs):
        return {"ok": True, "handle": {"port": 1}, "port": 1,
                "server": str(tmp_path / "llama-server"),
                "device": "cpu",
                "device_note": "fell back to the CPU"}

    ok, reason = automod._smoke_load_runner(
        tmp_path / "llama-server", model, device="gpu",
        start_server_fn=fake_start,
        stop_server_fn=lambda h: None)
    assert ok is False
    assert "CPU" in reason


def test_finish_refuses_unverified_runner_with_no_model(tmp_path):
    # An unverified download and no model to test it with does
    # NOT count as installed.
    binary = tmp_path / "bin" / "llama-server"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"MZ fake")
    os.chmod(binary, 0o755)
    ok, msg = automod._finish_runner_install(
        tmp_path, "Runner installed.", verified=False)
    assert ok is False
    assert "never verified" in msg
    assert "starter model" in msg


def test_runner_build_is_recorded_and_survives_a_choice(tmp_path):
    ok, err = runner_choice.record_runner_build(
        tmp_path, "/fake/bin/llama-server", version="llama-server 1.0",
        tag="b12359", verified=True, real_load=True,
        source="release-zip")
    assert ok is True, err
    rec = runner_choice.read_record(tmp_path)
    assert rec["runner_tag"] == "b12359"
    assert rec["runner_verified"] is True
    assert rec["runner_real_load"] is True
    # A later choice write keeps the build fields.
    ok, err = runner_choice.write_record(
        tmp_path, "llama", how="installed by the installer")
    assert ok is True, err
    rec = runner_choice.read_record(tmp_path)
    assert rec["runner"] == "llama"
    assert rec["runner_tag"] == "b12359"


# ----------------------------------------------------------------
# 4. No-AVX2 hard refusal + the Visual C++ runtime check
# ----------------------------------------------------------------

def test_llama_on_no_avx2_cpu_asks_first(tmp_path, monkeypatch):
    import install as installmod
    # The owner picks llama on a CPU without AVX2 and says no
    # to installing it anyway: GPT4All is installed instead.
    calls = {}

    def fake_gpt(base, python=None):
        calls["gpt4all"] = True
        return True, "GPT4All installed."

    def fake_llama(base, **kwargs):
        calls["llama"] = True
        return False, "must not be called"

    monkeypatch.setattr(installmod.automod, "install_gpt4all",
                        fake_gpt)
    monkeypatch.setattr(installmod.automod, "install_runner",
                        fake_llama)
    monkeypatch.setattr(installmod.automod, "find_runner",
                        lambda base: None)
    monkeypatch.setattr(installmod.automod, "find_gpt4all",
                        lambda python=None: False)
    monkeypatch.setattr(installmod, "ask", lambda q: False)
    ok = installmod._install_runner(
        tmp_path, py=sys.executable,
        choose_fn=lambda rec: "llama",
        probe={"has_avx2": False, "has_ssse3": True})
    assert ok is True
    assert calls.get("gpt4all") is True
    assert "llama" not in calls


def test_llama_on_no_avx2_cpu_override_installs_llama(
        tmp_path, monkeypatch):
    import install as installmod
    # The owner insists after the plain warning: llama is
    # installed as asked.
    calls = {}

    def fake_llama(base, **kwargs):
        calls["llama"] = True
        return True, "Runner installed."

    monkeypatch.setattr(installmod.automod, "install_runner",
                        fake_llama)
    monkeypatch.setattr(installmod.automod, "find_runner",
                        lambda base: None)
    monkeypatch.setattr(installmod.automod, "find_gpt4all",
                        lambda python=None: False)
    monkeypatch.setattr(installmod, "ask", lambda q: True)
    ok = installmod._install_runner(
        tmp_path, py=sys.executable,
        choose_fn=lambda rec: "llama",
        probe={"has_avx2": False, "has_ssse3": True})
    assert ok is True
    assert calls.get("llama") is True


def test_vc_redist_check_is_windows_only():
    import install as installmod
    # This sandbox is Linux: the check passes (there is no
    # such DLL here), and never blocks.
    assert installmod._vc_redist_missing() is False


def test_linux_runner_libs_missing_is_empty_here():
    # V40.1 (Nov 24, 2026): the Linux half of the VC-runtime
    # check — libgomp, libssl, libcrypto, libstdc++ are all
    # on this box, so nothing is missing, and the check never
    # blocks.
    import install as installmod
    assert installmod._linux_runner_libs_missing() == []


def test_linux_runner_libs_missing_names_the_missing(monkeypatch):
    # V40.1: when a library cannot be found, the missing ones
    # are named (the installer warning turns them into the apt
    # line). An uncheckable machine is treated as present.
    import install as installmod
    monkeypatch.setattr("ctypes.util.find_library",
                        lambda name: None if name == "gomp" else "libx")
    assert installmod._linux_runner_libs_missing() == ["gomp"]


# ----------------------------------------------------------------
# 5. The split missing-DLL diagnosis + Defender wording
# ----------------------------------------------------------------

def test_diagnosis_vcruntime_names_the_runtime():
    msg = runner.diagnose_server_exit(
        1, "error while loading shared libraries: vcruntime140.dll: "
           "cannot open shared object file\n", "/m/model.gguf")
    assert "Visual C++ runtime" in msg
    assert "aka.ms/vs/17/release/vc_redist.x64.exe" in msg
    assert "Reinstall the runner" not in msg


def test_diagnosis_empty_log_names_defender():
    msg = runner.diagnose_server_exit(1, "", "/m/model.gguf")
    assert "Defender" in msg
    assert "SmartScreen" in msg
    assert "Protection history" in msg


def test_transient_rule_no_longer_retries_oom():
    assert runner._startup_failure_is_transient(-9, "") is False
    assert runner._startup_failure_is_transient(
        1, "address already in use") is True


def test_server_command_caps_threads_at_16(monkeypatch):
    monkeypatch.setattr(runner.os, "cpu_count", lambda: 64)
    server = {"path": "/fake/bin/llama-server", "mode": "server",
              "kind": "cpu"}
    cmd = runner.build_server_command(server, "/m/model.gguf",
                                      4096, 8080)
    assert "-t" in cmd
    assert cmd[cmd.index("-t") + 1] == "16"


def test_log_tail_skips_wrens_own_start_header(tmp_path):
    log = tmp_path / "server.log"
    log.write_text("Wren start: model=x.gguf device=cpu context=1024 "
                   "free RAM=1.0 GB measured RAM=2.0 GB\n"
                   "llama_model_load: error: failed to load model\n")
    tail = runner.read_server_log_tail(str(log))
    assert "Wren start:" not in tail
    assert "failed to load model" in tail


# ----------------------------------------------------------------
# 6. Orphans + the start header
# ----------------------------------------------------------------

def test_orphan_scan_finds_nothing_when_nothing_runs():
    # No llama-server processes exist in the sandbox: the scan
    # is a no-op, and the cleanup stops nothing.
    assert runner._orphan_server_pids() == []
    assert runner.cleanup_orphan_servers() == 0


def test_stop_all_servers_with_nothing_held_is_quiet():
    runner.stop_all_servers()


def test_start_header_is_written(tmp_path):
    log_path = tmp_path / "server.log"
    with open(log_path, "wb") as f:
        runner._write_start_header(f, "/m/model.gguf", 4096, "cpu")
    text = log_path.read_text()
    assert text.startswith("Wren start: model=model.gguf")
    assert "device=cpu" in text
    assert "free RAM=" in text
    assert "measured RAM=" in text


# ----------------------------------------------------------------
# 7. GPT4All validates the file first
# ----------------------------------------------------------------

def test_gpt4all_load_refuses_a_damaged_file_first(tmp_path):
    # The fake GPT4All module is installed, but the file's
    # header is damaged: load() refuses before the native
    # loader is ever called (no instance is created).
    from tools import gpt4all_backend
    made = []

    class FakeGPT4All:
        def __init__(self, path):
            made.append(path)

        def generate(self, *a, **k):
            return "x"

    fake_mod = SimpleNamespace(GPT4All=FakeGPT4All)
    model = tmp_path / "SomeOtherModel.gguf"
    model.write_bytes(b"GGUF" + b"\x00" * 100)
    with mock.patch.dict(sys.modules, {"gpt4all": fake_mod}):
        out = gpt4all_backend.load(model)
    assert out["ok"] is False
    assert "header" in out["error"]
    assert "damaged" in out["error"]
    assert made == []


# ----------------------------------------------------------------
# 8. Picker validation through the launch verdict
# ----------------------------------------------------------------

def test_browsed_tampered_brain_is_refused(tmp_path, _tmp_hash_cache):
    # A browsed file with a sound header but tampered weights:
    # the pick is refused by the launch verdict, not stored.
    models = tmp_path / "models"
    models.mkdir()
    elsewhere = tmp_path / "elsewhere"
    fake = make_fake_gguf(
        elsewhere / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
        size_bytes=1024 * 1024, params=1_000_000)
    digest = hashlib.sha256(fake.read_bytes()).hexdigest()
    with mock.patch.dict(
            runner.KNOWN_MODEL_SHA256,
            {"Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": digest}):
        with open(fake, "r+b") as f:
            f.seek(-1, 2)
            last = f.read(1)
            f.seek(-1, 2)
            f.write(bytes([last[0] ^ 0xFF]))
        result = model_picker.set_pick(
            "brain", str(fake), models, base=tmp_path)
        assert result["ok"] is False
        assert "does not match the official file" in result["error"]
        assert model_picker.get_pick(
            "brain", models, base=tmp_path) == ""


def test_env_server_that_cannot_run_is_ignored(tmp_path, monkeypatch):
    # HELPER_LLAMA_SERVER pointing at a binary that cannot run
    # (--version fails) is skipped, not trusted.
    bad = tmp_path / "bad-server"
    bad.write_text("#!/bin/sh\nexit 1\n")
    os.chmod(bad, 0o755)
    monkeypatch.setenv("HELPER_LLAMA_SERVER", str(bad))
    # The env value is skipped, not trusted: whatever
    # find_server returns, it is never the bad binary (the dev
    # tree itself has a bin/llama-server, so the fall-through
    # may return that one instead).
    found = runner.find_server()
    assert found is None or found["path"] != str(bad)


# ----------------------------------------------------------------
# 9. The RAM-sweep fixes (route verdict + honest totals)
# ----------------------------------------------------------------

def test_route_uses_the_header_verdict_not_a_size_floor(tmp_path):
    # A 1B file at 55% of its expected size with a sound header
    # routes (the launch will judge it); a file at 45% with a
    # sound header routes too. The old 50% floor is gone: the
    # launch verdict is the routing verdict. The fakes carry a
    # small tensor table (1M params) so the tail check passes
    # at either size — a real 1B's tensor data could not fit
    # in a cut file, and the tail check would rightly refuse
    # that instead.
    expected = 807697440
    for frac in (0.55, 0.45):
        models = tmp_path / ("models%d" % int(frac * 100))
        make_fake_gguf(
            models / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
            size_bytes=int(expected * frac), params=1_000_000)
        route = brain.route("chat", models_dir=models)
        assert route["file"] == "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", \
            (frac, route)


def test_slots_total_counts_a_shared_file_once(tmp_path):
    # One 8B file picked for every GGUF slot: the "all slots at
    # once" total counts it once, not once per slot.
    models = tmp_path / "models"
    make_fake_gguf(models / "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf")
    for slot in ("brain", "brain2", "brain3"):
        model_picker.set_pick(
            slot, "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", models,
            base=tmp_path)
    summary = slots.slots_summary(models_dir=models)
    rows = [r for r in summary["slots"] if r["kind"] == "gguf"]
    per_row = sum(r["estimated_ram_gb"] for r in rows)
    # The total counts the one file once, not once per slot.
    assert per_row > summary["estimated_all_gb"]
    assert summary["estimated_all_gb"] > 0


# ----------------------------------------------------------------
# 10. The dependency requirement
# ----------------------------------------------------------------

def test_dependency_check_reports_a_bare_tree(tmp_path):
    report = dependency_check.check(tmp_path, auto_repair=False)
    assert set(report) == {"ok", "checks", "missing", "notes"}
    names = [c["name"] for c in report["checks"]]
    assert names == ["runner", "vc_runtime", "linux_runner_libs",
                     "voice_wheels",
                     "vosk_model", "small_models", "starter_model",
                     "piper_voice", "titanet", "clap", "ffmpeg",
                     "chromium"]
    assert report["ok"] is False
    assert any("No runner" in m for m in report["missing"])
    assert dependency_check.write_status(tmp_path, report) is True
    assert (tmp_path / "self" / "dependency-status.json").is_file()


def test_dependency_check_vosk_files_are_pinned():
    # The three files the voice code checks for, with the sizes
    # and hashes measured from the shipped copy.
    assert len(dependency_check.VOSK_FILES) == 3
    names = [f[0] for f in dependency_check.VOSK_FILES]
    assert names == ["am/final.mdl", "graph/Gr.fst",
                     "conf/model.conf"]
    sizes = [f[1] for f in dependency_check.VOSK_FILES]
    assert sizes == [15962575, 24013795, 290]


def test_starter_download_rejects_a_damaged_file(tmp_path, monkeypatch):
    # A 1B file with the right size but the wrong hash is NOT
    # "already there": the download starts again.
    models = tmp_path / "models"
    models.mkdir()
    final = models / fetch_model.MODEL_NAME
    # A 1B-sized file with the wrong bytes (a valid fake, sparse
    # — no copy: copying would write 807 MB of real zeros).
    make_fake_gguf(final)
    monkeypatch.setattr(
        automod, "MODEL_SHA256",
        "7ed39ee0638e18d3e47bf12e60e917c792ca5332606a72bd"
        "1882ab1f62a13a7a")
    monkeypatch.setattr(
        fetch_model, "MODEL_SHA256",
        "7ed39ee0638e18d3e47bf12e60e917c792ca5332606a72bd"
        "1882ab1f62a13a7a")
    spawns = []
    state, msg = automod.start_model_download(
        tmp_path, spawn=lambda cmd, cwd: spawns.append(cmd) or True)
    assert state == "started"
    assert "damaged" in msg
    assert spawns


def test_music_and_picture_refusals_name_the_remedy(tmp_path):
    # A machine that passes the hardware gate, with the
    # switches on, but no torch: the library refusal names the
    # pip command; the model refusal (reached when the
    # libraries are present — here, when a pipeline factory is
    # injected) names the download page and the target folder.
    probe = {"has_avx2": True, "has_ssse3": True, "cpu_count": 4}
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps(
        {"master": True, "music_gen": True, "image_gen": True}))
    st = music_gen.MusicRunner(
        hardware_probe=probe, switches_path=switches).status()
    assert st["state"] == "missing_library"
    # V36 (Nov 18): the music libraries install themselves
    # automatically on the first tune request (the picture
    # installer provides torch + transformers) — the remedy is
    # the download, not a pip command. (The venv command only
    # appears when that install itself fails — see
    # test_install_picture_libraries_failure_names_venv_command
    # in test_slots.py.)
    assert "download automatically" in st["detail"]
    st = music_gen.MusicRunner(
        hardware_probe=probe, switches_path=switches,
        pipeline_factory=lambda *a, **k: None).status()
    assert st["state"] == "missing_model"
    assert "huggingface.co/facebook/musicgen-small" in st["detail"]
    st = image_gen.ImageRunner(
        hardware_probe=probe, switches_path=switches).status()
    assert st["state"] == "missing_library"
    # V36 (Nov 18): the picture libraries install themselves
    # automatically on the first picture request — the remedy
    # is the download, not a pip command. (The pip command
    # only appears when that install itself fails — see
    # test_install_picture_libraries_failure_names_venv_command
    # in test_slots.py, which pins the venv command form.)
    assert "download automatically" in st["detail"]
    st = image_gen.ImageRunner(
        hardware_probe=probe, switches_path=switches,
        pipeline_factory=lambda *a, **k: None).status()
    assert st["state"] == "missing_model"
    assert "huggingface.co/runwayml/stable-diffusion-v1-5" in st["detail"]
