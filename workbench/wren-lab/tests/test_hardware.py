"""Hardware fingerprint + remembered runner choice (Bunny's
hardware-swap order, Nov 21 ~01:50 CST, reaffirmed ~22:38 CST):
Wren must be able to use its memory anywhere — the pinned
llama-server died with Illegal instruction on every BERT-encoder
load on the AMD EPYC 9D64, while the same binary + models work
on the 9D25 the VM moved to since. These tests use a tmp base
throughout: no test here touches the real self/hardware.json,
and no test here starts a server (the fallback itself is proven
in test_hardware_fallback.py, with stub binaries).
"""

import json
import os
from pathlib import Path

import pytest

from tools import hardware as hw


def _fp(cpu_model="AMD EPYC 9D64", flags=("avx2", "avx512f"),
        gpu=None, fast_size=1234, fast_mtime=1700000000.0):
    """A fingerprint dict in the shape fingerprint() returns."""
    return {
        "cpu_model": cpu_model,
        "cpu_flags": list(flags),
        "cpu_count": 4,
        "ram_bytes": 8_000_000_000,
        "gpu": gpu,
        "fast_runner": {"path": "/fake/bin/llama-server",
                        "size": fast_size, "mtime": fast_mtime},
    }


def _record(fp, runner="fast", reason="first run"):
    """The record write_record would write for this fingerprint."""
    return {
        "version": 1,
        "cpu_model": fp["cpu_model"],
        "cpu_flags": list(fp["cpu_flags"]),
        "cpu_count": fp["cpu_count"],
        "ram_bytes": fp["ram_bytes"],
        "gpu": fp["gpu"],
        "fast_runner": dict(fp["fast_runner"]),
        "runner": runner,
        "runner_reason": reason,
        "date": "2026-11-21",
    }


# ----------------------------------------------------------------
# fingerprint
# ----------------------------------------------------------------

def test_fingerprint_reads_this_machine(tmp_path):
    fp = hw.fingerprint(tmp_path)
    assert fp["cpu_model"], "the chip model must be read"
    assert isinstance(fp["cpu_flags"], list)
    assert fp["cpu_count"] is None or fp["cpu_count"] >= 1
    # The flag normalisation (the underscore bug): the kernel
    # spells some AVX512 sub-features with an underscore
    # ("avx512_vnni") and some without ("avx512vbmi") — both
    # spellings must land in the fingerprint, normalised.
    if "avx512f" in fp["cpu_flags"]:
        assert "avx512vnni" in fp["cpu_flags"]
    # No fast binary in a tmp base: the identity names the path
    # it would have, with no size or mtime — never a crash.
    assert fp["fast_runner"]["path"].endswith("llama-server")
    assert fp["fast_runner"]["size"] is None
    assert fp["fast_runner"]["mtime"] is None


def test_fingerprint_never_raises(tmp_path):
    # A base that is a file, not a directory: everything that
    # reads from it must fail soft, never raise.
    assert isinstance(hw.fingerprint(tmp_path / "not-a-dir"),
                      dict)


# ----------------------------------------------------------------
# decide: fast first, remembered when nothing changed
# ----------------------------------------------------------------

def test_decide_no_record_is_fast_first_run():
    assert hw.decide(_fp(), None) == ("fast", "first run")
    # An empty record is not "no record": it is a record that
    # names a different (empty) chip, so the fast one is tried
    # again first — still fast, for the "chip changed" reason.
    assert hw.decide(_fp(), {}) == ("fast", "chip changed")


def test_decide_same_chip_remembers_fast():
    fp = _fp()
    assert hw.decide(fp, _record(fp, "fast")) == ("fast", "remembered")


def test_decide_same_chip_remembers_generic():
    # The never-stuck-slow rule: a chip that already proved the
    # fast runner crashes starts on the plain runner, no probe.
    fp = _fp()
    assert hw.decide(fp, _record(fp, "generic")) == (
        "generic", "remembered")


def test_decide_chip_changed_goes_fast_again():
    fp = _fp()
    old = _record(_fp(cpu_model="AMD EPYC 9D25"), "generic")
    assert hw.decide(fp, old) == ("fast", "chip changed")


def test_decide_flags_changed_goes_fast_again():
    fp = _fp()
    old = _record(_fp(flags=("avx2",)), "generic")
    assert hw.decide(fp, old) == ("fast", "chip changed")


def test_decide_runner_updated_goes_fast_again():
    fp = _fp()
    old = _record(_fp(fast_size=9999), "generic")
    assert hw.decide(fp, old) == ("fast", "runner updated")


def test_decide_never_raises():
    assert hw.decide(None, None) == ("fast", "first run")
    # An empty fingerprint matches an empty record exactly, so
    # the remembered runner stands — degenerate input, safe
    # output, and still never a raise.
    assert hw.decide({}, {"runner": "generic"}) == (
        "generic", "remembered")


# ----------------------------------------------------------------
# record: write / read / corrupt
# ----------------------------------------------------------------

def test_record_round_trip_in_tmp_base(tmp_path):
    fp = _fp()
    assert hw.write_record(tmp_path, fp, "generic",
                           "chip-crash fallback") is True
    record = hw.read_record(tmp_path)
    assert record is not None
    assert record["runner"] == "generic"
    assert record["cpu_model"] == fp["cpu_model"]
    assert record["fast_runner"]["size"] == 1234
    assert (tmp_path / "self" / "hardware.json").is_file()


def test_read_record_missing_is_none(tmp_path):
    assert hw.read_record(tmp_path) is None


def test_read_record_corrupt_is_none_and_quarantined(tmp_path):
    path = tmp_path / "self" / "hardware.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert hw.read_record(tmp_path) is None
    # Quarantined: the corrupt file is moved aside as
    # "hardware.json.corrupt-<date>", never left in place to
    # be read as a record again.
    assert not path.exists()
    assert list((tmp_path / "self").glob("*.corrupt-*"))


def test_read_record_wrong_runner_is_none(tmp_path):
    path = tmp_path / "self" / "hardware.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"runner": "cuda"}),
                    encoding="utf-8")
    assert hw.read_record(tmp_path) is None


def test_preferred_runner_no_record_is_fast(tmp_path):
    assert hw.preferred_runner(tmp_path) == "fast"


def test_preferred_runner_remembers_generic(tmp_path):
    fp = hw.fingerprint(tmp_path)
    hw.write_record(tmp_path, fp, "generic", "chip-crash fallback")
    assert hw.preferred_runner(tmp_path) == "generic"


def test_preferred_runner_chip_changed_is_fast(tmp_path):
    fp = hw.fingerprint(tmp_path)
    hw.write_record(tmp_path, fp, "generic", "chip-crash fallback")
    # The record says generic, but for a different chip.
    path = tmp_path / "self" / "hardware.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["cpu_model"] = "Some Other Chip 9999"
    path.write_text(json.dumps(record), encoding="utf-8")
    assert hw.preferred_runner(tmp_path) == "fast"


def test_note_runner_choice_writes_the_record(tmp_path):
    fp = _fp()
    assert hw.note_runner_choice(tmp_path, fp, "generic",
                                 "chip-crash fallback") is True
    assert hw.read_record(tmp_path)["runner"] == "generic"


# ----------------------------------------------------------------
# swap_message: plain words, only when something changed
# ----------------------------------------------------------------

def test_swap_message_first_start_says_nothing():
    assert hw.swap_message(None, _fp()) == ""


def test_swap_message_same_hardware_says_nothing():
    fp = _fp()
    assert hw.swap_message(_record(fp, "generic"), fp) == ""


def test_swap_message_chip_change_names_both():
    fp = _fp(cpu_model="AMD EPYC 9D25")
    old = _record(_fp(cpu_model="AMD EPYC 9D64"), "fast")
    msg = hw.swap_message(old, fp)
    assert "AMD EPYC 9D64" in msg
    assert "AMD EPYC 9D25" in msg
    assert "setting myself up" in msg


def test_swap_message_card_added_and_gone():
    gpu = {"name": "NVIDIA GeForce RTX 4060", "vram_gb": 8.0}
    fp = _fp(gpu=gpu)
    msg = hw.swap_message(_record(_fp(gpu=None), "fast"), fp)
    assert "added a graphics card" in msg
    assert "RTX 4060" in msg
    msg = hw.swap_message(_record(_fp(gpu=gpu), "fast"),
                          _fp(gpu=None))
    assert "is gone" in msg
    assert "processor again" in msg


def test_swap_message_card_changed():
    old_gpu = {"name": "NVIDIA GeForce GTX 1060", "vram_gb": 6.0}
    new_gpu = {"name": "NVIDIA GeForce RTX 4060", "vram_gb": 8.0}
    msg = hw.swap_message(_record(_fp(gpu=old_gpu), "fast"),
                          _fp(gpu=new_gpu))
    assert "GTX 1060" in msg and "RTX 4060" in msg


# ----------------------------------------------------------------
# check_startup: once per start, writes only when changed
# ----------------------------------------------------------------

def test_check_startup_first_run_writes_and_says_nothing(tmp_path):
    result = hw.check_startup(tmp_path)
    assert result["changed"] is True
    assert result["message"] == ""
    assert result["runner"] == "fast"
    assert hw.read_record(tmp_path) is not None


def test_check_startup_second_run_is_quiet(tmp_path):
    hw.check_startup(tmp_path)
    result = hw.check_startup(tmp_path)
    assert result["changed"] is False
    assert result["message"] == ""
    assert result["runner"] == "fast"


def test_check_startup_chip_change_is_noticed(tmp_path):
    hw.check_startup(tmp_path)
    path = tmp_path / "self" / "hardware.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["cpu_model"] = "AMD EPYC 9D64"
    path.write_text(json.dumps(record), encoding="utf-8")
    result = hw.check_startup(tmp_path)
    assert result["changed"] is True
    assert "9D64" in result["message"]
    assert "setting myself up" in result["message"]
    # The new chip is remembered now: the next start is quiet.
    assert hw.check_startup(tmp_path)["changed"] is False


def test_check_startup_corrupt_record_is_a_first_run(tmp_path):
    path = tmp_path / "self" / "hardware.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    result = hw.check_startup(tmp_path)
    assert result["runner"] == "fast"
    assert result["message"] == ""
    assert hw.read_record(tmp_path) is not None


def test_check_startup_never_raises(tmp_path):
    result = hw.check_startup(tmp_path / "not-a-dir")
    assert result["runner"] == "fast"
    assert result["message"] == ""


# ----------------------------------------------------------------
# Windows DLL helpers (Linux: sync is a no-op; apply/restore
# themselves are pure file moves and are proven here so the
# Windows path is not untested code)
# ----------------------------------------------------------------

def test_apply_and_restore_chip_dlls(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("ggml-cpu-x64.dll", "ggml-cpu-zen4.dll",
                 "ggml-cpu-icelake.dll", "ggml-base.dll"):
        (bin_dir / name).write_bytes(b"fake dll")
    moved, err = hw.apply_generic_dlls(bin_dir)
    assert err is None
    # The chip DLLs move aside; the plain x64 one and
    # ggml-base stay — the old setup is never deleted.
    assert sorted(moved) == ["ggml-cpu-icelake.dll",
                             "ggml-cpu-zen4.dll"]
    assert (bin_dir / "ggml-cpu-x64.dll").is_file()
    assert (bin_dir / "ggml-base.dll").is_file()
    assert (bin_dir / "cpu-backup" / "ggml-cpu-zen4.dll").is_file()
    restored, err = hw.restore_chip_dlls(bin_dir)
    assert err is None
    assert sorted(restored) == ["ggml-cpu-icelake.dll",
                                "ggml-cpu-zen4.dll"]
    assert (bin_dir / "ggml-cpu-zen4.dll").is_file()


def test_apply_generic_dlls_is_idempotent(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ggml-cpu-zen4.dll").write_bytes(b"fake dll")
    moved, _ = hw.apply_generic_dlls(bin_dir)
    assert moved == ["ggml-cpu-zen4.dll"]
    moved, err = hw.apply_generic_dlls(bin_dir)
    assert err is None
    assert moved == []


def test_sync_cpu_dlls_is_a_noop_off_windows(tmp_path):
    if os.name == "nt":
        pytest.skip("Windows-only behaviour")
    changed, err = hw.sync_cpu_dlls(tmp_path, "generic")
    assert err is None
    assert changed == []
