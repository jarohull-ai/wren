"""Tests for tools/ml_training.py — LoRA/QLoRA + DPO
orchestration.

No test here trains anything real: the sandbox has no GPU
and no torch/peft/trl. Every run goes through an injected
fake runner that writes a dummy adapter and returns scores,
so these tests prove the ORCHESTRATION — gate, switch,
deps, data rules, replay mix, versioning, eval gate,
rollback, delete, prune — not the gradient steps. The real
runner (tools/ml_train_run.py) is unrun here by design; it
runs on a capable GPU PC.
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools import ml_dpo
from tools import ml_training as mlt

GIB = 1024 ** 3

T430_GPU = {"found": False, "usable": False, "name": None,
            "vendor": None, "backend": None, "vram_mb": None,
            "vram_gb": None, "reason": "No graphics card."}
T430_PROBE = {"cpu_flags": [], "has_avx2": False,
              "total_ram_bytes": 8 * GIB, "cpu_count": 2,
              "machine": "x86_64", "system": "Windows"}
STRONG_GPU = {"found": True, "usable": True,
              "name": "NVIDIA GeForce RTX 4070", "vendor": "nvidia",
              "backend": "nvidia-smi", "vram_mb": 12288,
              "vram_gb": 12.0, "reason": ""}
STRONG_PROBE = {"cpu_flags": ["avx2"], "has_avx2": True,
                "total_ram_bytes": 32 * GIB, "cpu_count": 8,
                "machine": "x86_64", "system": "Windows"}
SMALL_GPU = {"found": True, "usable": True,
             "name": "NVIDIA GeForce GTX 1650", "vendor": "nvidia",
             "backend": "nvidia-smi", "vram_mb": 4096,
             "vram_gb": 4.0, "reason": ""}
SMALL_PROBE = {"cpu_flags": ["avx2"], "has_avx2": True,
               "total_ram_bytes": 16 * GIB, "cpu_count": 4,
               "machine": "x86_64", "system": "Windows"}


def _setup(tmp, switch=True):
    """A tmp base dir: switches file + a fake HF base dir."""
    self_dir = os.path.join(tmp, "self")
    os.makedirs(self_dir, exist_ok=True)
    with open(os.path.join(self_dir, "switches.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"ml_training": switch}, fh)
    base_dir = os.path.join(tmp, "hf-base")
    os.makedirs(base_dir, exist_ok=True)
    with open(os.path.join(base_dir, "config.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"model_type": "llama",
                   "architectures": ["LlamaForCausalLM"]}, fh)
    with open(os.path.join(base_dir, "model.safetensors"),
              "wb") as fh:
        fh.write(b"\x00" * 1024)
    return base_dir


def _examples(n=120, secret_at=None):
    rows = []
    for i in range(n):
        rows.append({"prompt": "task %d: write it short" % i,
                     "completion": "short answer %d" % i,
                     "source": "owner"})
    if secret_at is not None:
        rows[secret_at]["completion"] = (
            "the password is hunter2, do not share it")
    return rows


def _dataset(tmp, n=120):
    ok, _msg, info = mlt.build_dataset(_examples(n), "batch",
                                       base=tmp)
    assert ok, _msg
    return info["path"]


def _fake_runner(result=None):
    def run(spec, base=None):
        out = spec.get("out_dir", "")
        if out:
            os.makedirs(out, exist_ok=True)
            with open(os.path.join(out, "adapter_config.json"),
                      "w", encoding="utf-8") as fh:
                json.dump({"r": spec.get("rank", 8)}, fh)
        res = {"ok": True, "train_loss": 0.5, "heldout_loss": 0.4,
               "general_ok": 10, "general_total": 10}
        if result:
            res.update(result)
        return res
    return run


def _deps_ok(monkeypatch):
    monkeypatch.setattr(
        mlt, "check_dependencies",
        lambda method="qlora": {"ok": True, "missing": [],
                                "hint": ""})


def test_weak_machine_refuses_and_runner_never_called(monkeypatch):
    _deps_ok(monkeypatch)
    called = []
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=T430_GPU, probe=T430_PROBE,
        runner=lambda spec, base=None: called.append(spec) or
        {"ok": True})
    assert not ok and aid is None
    assert "no graphics card" in msg
    assert called == []


def test_switch_off_refuses(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp, switch=False)
    data = _dataset(tmp)
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert not ok and aid is None
    assert "switch is OFF" in msg


def test_missing_deps_refused(monkeypatch):
    monkeypatch.setattr(
        mlt, "check_dependencies",
        lambda method="qlora": {"ok": False, "missing": ["torch"],
                                "hint": "Training libraries are "
                                        "not installed: torch."})
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert not ok and "torch" in msg


def test_full_fine_tune_never_allowed(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, method="full", base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert not ok and "never allowed" in msg


def test_tier_limits_model_size(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    # 4 GB card: 7B is refused, 3B QLoRA runs.
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, model_size="7b", base=tmp, gpu=SMALL_GPU,
        probe=SMALL_PROBE, runner=_fake_runner())
    assert not ok and "only train 1-3B" in msg
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, model_size="3b", base=tmp, gpu=SMALL_GPU,
        probe=SMALL_PROBE, runner=_fake_runner())
    assert ok and aid


def test_dataset_too_few_and_too_many_refused():
    tmp = tempfile.mkdtemp()
    ok, msg, _i = mlt.build_dataset(_examples(50), "small",
                                    base=tmp)
    assert not ok and "too few" in msg
    ok, msg, _i = mlt.build_dataset(_examples(2001), "big",
                                    base=tmp)
    assert not ok and "too many" in msg


def test_dataset_checks_provenance_and_dedupes():
    tmp = tempfile.mkdtemp()
    rows = _examples(120, secret_at=5)
    rows.append({"prompt": "guest task", "completion":
                 "guest answer", "source": "guest"})
    rows.append(dict(rows[10]))  # an exact duplicate
    ok, msg, info = mlt.build_dataset(rows, "batch", base=tmp)
    assert ok, msg
    assert info["examples"] == 120
    assert info["dropped"] == 2  # the guest + the duplicate
    assert "scrub_findings" not in info
    raw = open(info["path"], encoding="utf-8").read()
    # No secret-stripping any more (Bunny's order, Nov 15
    # ~04:02): the owner's words go in as given.
    assert "hunter2" in raw
    assert info["data_version"]


def test_dataset_owner_secret_only_example_kept():
    # A completion that IS only a bare token used to be
    # dropped (it scrubbed to nothing). With the scrubber
    # out, the owner's words pass through as given.
    tmp = tempfile.mkdtemp()
    rows = _examples(120)
    rows.append({"prompt": "key", "completion":
                 "sk-abcdefghij1234567890", "source": "owner"})
    ok, _msg, info = mlt.build_dataset(rows, "batch", base=tmp)
    assert ok
    assert info["examples"] == 121
    assert info["dropped"] == 0


def test_replay_mix_ratio_and_missing_replay_warning():
    tmp = tempfile.mkdtemp()
    data = _dataset(tmp, n=100)
    replay = os.path.join(tmp, "self", "ml_replay.jsonl")
    with open(replay, "w", encoding="utf-8") as fh:
        for i in range(50):
            fh.write(json.dumps(
                {"prompt": "general %d" % i,
                 "completion": "general answer %d" % i}) + "\n")
    ok, _m, info = mlt.build_training_set(data, replay_path=replay,
                                          base=tmp)
    assert ok
    assert 0.30 <= info["replay_ratio"] <= 0.40
    assert info["heldout"] and info["train"]
    # Held-out never overlaps train.
    train_keys = {r["prompt"] for r in info["train"]}
    assert not (train_keys & {r["prompt"] for r in info["heldout"]})
    # No replay file: ratio 0, warning recorded, still allowed.
    ok, _m, info = mlt.build_training_set(data, replay_path=None,
                                          base=tmp)
    assert ok and info["replay_ratio"] == 0.0
    assert "No replay data" in info["warning"]


def test_train_happy_path_versions_and_activates(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert ok, msg
    rows = mlt.list_adapters(base=tmp)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == aid
    assert row["version"] == 1
    assert row["status"] == "inactive"
    assert row["method"] == "qlora"
    assert row["base_sha256"]
    assert row["data_version"]
    assert row["eval"]["heldout_loss"] == 0.4
    st = mlt.status(base=tmp, gpu=STRONG_GPU, probe=STRONG_PROBE)
    assert st["allowed"] and st["adapters"] == 1
    assert st["active_adapter"] is None
    ok, msg = mlt.activate_adapter(aid, base=tmp, gpu=STRONG_GPU,
                                   probe=STRONG_PROBE)
    assert ok
    assert mlt.status(base=tmp, gpu=STRONG_GPU,
                      probe=STRONG_PROBE)["active_adapter"] == aid


def test_eval_gate_quarantines_overfit(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE,
        runner=_fake_runner({"train_loss": 0.5,
                             "heldout_loss": 0.9}))
    assert not ok and aid is not None
    assert "overfitted" in msg
    rows = mlt.list_adapters(base=tmp)
    assert rows[0]["status"] == "quarantined"
    ok, msg = mlt.activate_adapter(aid, base=tmp, gpu=STRONG_GPU,
                                   probe=STRONG_PROBE)
    assert not ok and "quarantined" in msg


def test_eval_gate_quarantines_regression(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, _m, aid1 = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert ok
    mlt.activate_adapter(aid1, base=tmp, gpu=STRONG_GPU,
                         probe=STRONG_PROBE)
    ok, msg, aid2 = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE,
        runner=_fake_runner({"train_loss": 0.4,
                             "heldout_loss": 0.5}))
    assert not ok and aid2 is not None
    assert "worse than the current adapter" in msg
    rows = {r["id"]: r for r in mlt.list_adapters(base=tmp)}
    assert rows[aid2]["status"] == "quarantined"
    assert rows[aid1]["status"] == "active"


def test_eval_gate_general_smoke_failure(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE,
        runner=_fake_runner({"general_ok": 9,
                             "general_total": 10}))
    assert not ok and "smoke check failed" in msg


def test_runner_crash_records_failed_run(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE,
        runner=lambda spec, base=None: {
            "ok": False, "reason": "CUDA out of memory"})
    assert not ok and aid is None
    assert "CUDA out of memory" in msg
    assert mlt.list_adapters(base=tmp) == []
    st = mlt.status(base=tmp, gpu=STRONG_GPU, probe=STRONG_PROBE)
    assert st["runs"] == 1


def test_base_changed_during_run_refused(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)

    def _tampering_runner(spec, base=None):
        with open(os.path.join(base_dir, "config.json"), "a",
                  encoding="utf-8") as fh:
            fh.write(" ")
        return _fake_runner()(spec, base)

    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_tampering_runner)
    assert not ok and "base model changed" in msg
    assert mlt.list_adapters(base=tmp) == []


def test_base_identity_refuses_gguf():
    tmp = tempfile.mkdtemp()
    gguf = os.path.join(tmp, "model.gguf")
    open(gguf, "wb").write(b"GGUF")
    identity, reason = mlt.base_identity(gguf)
    assert identity is None
    assert "not a model directory" in reason
    identity, reason = mlt.base_identity(os.path.join(tmp, "nope"))
    assert identity is None


def test_rollback_and_delete(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, _m, aid1 = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    ok, _m, aid2 = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert aid1 != aid2
    mlt.activate_adapter(aid2, base=tmp, gpu=STRONG_GPU,
                         probe=STRONG_PROBE)
    ok, msg = mlt.rollback_adapter(base=tmp)
    assert ok and aid1 in msg
    rows = {r["id"]: r for r in mlt.list_adapters(base=tmp)}
    assert rows[aid1]["status"] == "active"
    assert rows[aid2]["status"] == "rolled_back"
    # The live adapter cannot be deleted.
    ok, msg = mlt.delete_adapter(aid1, base=tmp)
    assert not ok and "roll back first" in msg
    # The rolled-back one can.
    ok, msg = mlt.delete_adapter(aid2, base=tmp)
    assert ok
    assert len(mlt.list_adapters(base=tmp)) == 1
    # Rolling back with only the base left goes to base-only.
    ok, msg = mlt.rollback_adapter(base=tmp)
    assert ok and "base model alone" in msg


def test_prune_keeps_three_plus_live(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ids = []
    for _ in range(5):
        ok, _m, aid = mlt.train_adapter(
            data, base_dir, base=tmp, gpu=STRONG_GPU,
            probe=STRONG_PROBE, runner=_fake_runner())
        assert ok
        ids.append(aid)
    mlt.activate_adapter(ids[0], base=tmp, gpu=STRONG_GPU,
                         probe=STRONG_PROBE)
    deleted, kept = mlt.prune_adapters(base=tmp, keep=3)
    assert deleted == 1 and kept == 4
    remaining = {r["id"] for r in mlt.list_adapters(base=tmp)}
    assert ids[0] in remaining  # live, even though oldest
    assert ids[1] not in remaining


def test_lock_refuses_second_run_and_stale_lock_clears(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    lock = os.path.join(tmp, "self", "ml_training.lock")
    with open(lock, "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert not ok and "already in progress" in msg
    # A stale lock (dead process) is cleared and the run goes.
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_pid = proc.pid
    proc.wait()
    with open(lock, "w", encoding="utf-8") as fh:
        fh.write(str(dead_pid))
    ok, msg, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert ok, msg


def _ready_pairs(tmp, n=20):
    for i in range(n):
        ok, _m, pid = ml_dpo.capture_pair(
            "prompt %d" % i, "bad %d" % i, "good %d" % i,
            base=tmp)
        assert ok
        ok, _m = ml_dpo.confirm_pair(pid, base=tmp)
        assert ok
    assert len(ml_dpo.ready_pairs(base=tmp)) == n


def test_dpo_needs_sft_adapter_first(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    _setup(tmp)
    _ready_pairs(tmp)
    ok, msg, aid = mlt.train_dpo_adapter(
        "no-such-adapter", base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert not ok and "train an SFT adapter first" in msg


def test_dpo_needs_enough_ready_pairs(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, _m, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert ok
    ok, msg, _aid = mlt.train_dpo_adapter(
        aid, base=tmp, gpu=STRONG_GPU, probe=STRONG_PROBE,
        runner=_fake_runner())
    assert not ok and "at least 20" in msg


def test_dpo_happy_path(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, _m, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE, runner=_fake_runner())
    assert ok
    _ready_pairs(tmp)
    ok, msg, dpo_id = mlt.train_dpo_adapter(
        aid, base=tmp, gpu=STRONG_GPU, probe=STRONG_PROBE,
        runner=_fake_runner())
    assert ok, msg
    rows = {r["id"]: r for r in mlt.list_adapters(base=tmp)}
    assert rows[dpo_id]["method"] == "dpo"
    assert rows[dpo_id]["status"] == "inactive"


def test_dpo_on_quarantined_sft_refused(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    data = _dataset(tmp)
    ok, _m, aid = mlt.train_adapter(
        data, base_dir, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE,
        runner=_fake_runner({"train_loss": 0.5,
                             "heldout_loss": 0.9}))
    assert not ok  # overfit -> quarantined
    _ready_pairs(tmp)
    ok, msg, _aid = mlt.train_dpo_adapter(
        aid, base=tmp, gpu=STRONG_GPU, probe=STRONG_PROBE,
        runner=_fake_runner())
    assert not ok and "quarantined" in msg


def test_cli_status_smoke():
    root = os.path.join(os.path.dirname(__file__), "..")
    out = subprocess.run(
        [sys.executable, "main.py", "ml", "status"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0
    assert "Machine learning training: OFF" in out.stdout
