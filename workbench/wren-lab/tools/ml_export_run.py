"""The GPU-box export worker for Wren PC (Nov 23, 2026).

This script does the actual merge / convert / quantize.
It runs as a SUBPROCESS of ``tools/ml_export.py`` so a
merge or converter crash cannot take Wren down with it,
and it is the OTHER script in the ML subsystem that
imports torch / transformers / peft (the training runner,
``tools/ml_train_run.py``, is the first). It never touches
the base model weights and never touches the live brain
file — it reads the base and the adapter, and writes ONE
new GGUF file at the spec's out_path.

HONEST LIMIT — READ THIS: this script has NEVER RUN in
this sandbox (no torch/peft/transformers, no llama.cpp
converter or quantizer here) and cannot run on her T430.
It is written from the HF/PEFT and llama.cpp APIs as
documented and must be run once on a capable GPU PC
(the training box) before anyone claims it works. The
orchestrator (``tools/ml_export``) refuses to call it
when the libraries or the export tools are missing, and
the decide slot falls back to the stock brain when no
export is live — so a broken export fails LOUD, never
silent.

Inputs (spec JSON):
  adapter_dir: PEFT adapter directory (adapter_config.json
    + adapter_model.safetensors/.bin — NOT a GGUF file)
  base_dir: HF-format model directory (config.json +
    model files — NOT a GGUF file; the orchestrator
    already refuses GGUF, this script refuses again
    defensively)
  out_path: where the finished Q4_K_M GGUF goes (a NEW
    file under the adapter's exported/ directory)
  quant: Q4_K_M (default) | Q4_0 | Q5_K_M | Q8_0 | F16
  converter: path to llama.cpp convert_hf_to_gguf.py
  quantizer: path to a built llama-quantize binary

Outputs (result JSON):
  ok, exported_path, sha256, size, quant — or ok False
  + reason. The result file is always written, even on
  failure, so the orchestrator never has to guess.

Steps: merge the adapter into the base (PEFT
merge_and_unload, on CPU — a 1B merge is minutes and
keeps the graphics card free), save the merged HF model
to a temp dir, convert it to an f16 GGUF, quantize that
to the requested quant, verify the result is a GGUF,
then delete the temp merged model and the intermediate
f16 GGUF. On failure the intermediates are LEFT where
they are, and the reason says where, so the owner can
look at them instead of guessing.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ALLOWED_QUANTS = ("Q4_K_M", "Q4_0", "Q5_K_M", "Q8_0", "F16")


def _fail(result_path, reason):
    payload = {"ok": False, "reason": reason}
    try:
        Path(result_path).write_text(
            json.dumps(payload), encoding="utf-8")
    except OSError:
        pass
    print("Export failed: %s" % reason, file=sys.stderr)
    return 2


def _ok(result_path, exported_path, sha256, size, quant):
    payload = {"ok": True, "exported_path": str(exported_path),
               "sha256": sha256, "size": size, "quant": quant}
    Path(result_path).write_text(
        json.dumps(payload), encoding="utf-8")
    return 0


def _run_step(cmd, what, timeout=3600):
    """Run one export step. Returns (ok, tail_or_empty).
    A step that dies, times out, or prints nothing useful
    still gets plain words, never a bare traceback."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, ("The %s step did not finish in %d "
                       "minutes — it was stopped."
                       % (what, timeout // 60))
    except Exception as exc:
        return False, ("I could not start the %s step (%s)."
                       % (what, exc))
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-500:].strip()
        return False, ("The %s step failed: %s"
                       % (what, tail or "no error message"))
    return True, ""


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args(argv)

    try:
        spec = json.loads(Path(args.spec).read_text(
            encoding="utf-8"))
    except Exception:
        return _fail(args.result, "The export spec was unreadable.")

    quant = spec.get("quant", "Q4_K_M")
    if quant not in ALLOWED_QUANTS:
        return _fail(args.result,
                     "Quant %r is not one I export." % (quant,))
    adapter_dir = Path(spec.get("adapter_dir", ""))
    if not (adapter_dir / "adapter_config.json").is_file():
        return _fail(args.result,
                     "The adapter directory has no "
                     "adapter_config.json — that is not a trained "
                     "adapter.")
    if not ((adapter_dir / "adapter_model.safetensors").is_file()
            or (adapter_dir / "adapter_model.bin").is_file()):
        return _fail(args.result,
                     "The adapter directory has no adapter "
                     "weights — that is not a trained adapter.")
    base_dir = Path(spec.get("base_dir", ""))
    if not (base_dir / "config.json").is_file():
        return _fail(args.result,
                     "The base model directory has no config.json "
                     "— the export needs an HF-format model "
                     "folder, not a GGUF file.")
    converter = Path(spec.get("converter", ""))
    if not converter.is_file():
        return _fail(args.result,
                     "The converter is missing: %s. The export "
                     "needs llama.cpp's convert_hf_to_gguf.py — "
                     "set HELPER_LLAMA_CPP_DIR to a llama.cpp "
                     "checkout, then try again." % converter)
    quantizer = Path(spec.get("quantizer", ""))
    if not quantizer.is_file():
        return _fail(args.result,
                     "The quantizer is missing: %s. The export "
                     "needs a built llama-quantize binary — "
                     "build the llama-quantize target in a "
                     "llama.cpp checkout, then try again."
                     % quantizer)
    out_path = Path(spec.get("out_path", ""))
    if not out_path.name.endswith(".gguf"):
        return _fail(args.result,
                     "The export path must end in .gguf.")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return _fail(args.result,
                     "I could not make the export folder: %s."
                     % out_path.parent)

    merged_dir = out_path.parent / "merged-tmp"
    f16_path = out_path.parent / (out_path.stem + "-f16.gguf")
    try:
        import torch
        from transformers import (AutoModelForCausalLM,
                                  AutoTokenizer)
        from peft import PeftModel
    except Exception:
        return _fail(args.result,
                     "The export libraries are not installed "
                     "(torch, transformers, peft). Install them "
                     "first — Wren never installs them itself.")

    try:
        base = AutoModelForCausalLM.from_pretrained(
            str(base_dir), torch_dtype=torch.float16)
        model = PeftModel.from_pretrained(base, str(adapter_dir))
        merged = model.merge_and_unload()
        merged.save_pretrained(str(merged_dir))
        tokenizer = AutoTokenizer.from_pretrained(str(base_dir))
        tokenizer.save_pretrained(str(merged_dir))
    except Exception as exc:
        return _fail(args.result,
                     "The merge failed: %s" % (exc,))
    # A failure below returns early, so the cleanup after
    # this block only runs on success — on failure the
    # intermediates stay for inspection, as the failure
    # message says.
    ok, why = _run_step(
        [sys.executable, str(converter), str(merged_dir),
         "--outfile", str(f16_path), "--outtype", "f16"],
        "convert")
    if not ok:
        return _fail(args.result, why + " The merged model "
                     "is still at %s — nothing was deleted."
                     % merged_dir)
        ok, why = _run_step(
            [str(quantizer), str(f16_path), str(out_path), quant],
            "quantize")
        if not ok:
            return _fail(args.result, why + " The merged model "
                         "is still at %s and the f16 GGUF at %s — "
                         "nothing was deleted."
                         % (merged_dir, f16_path))
        # A failure above returns from inside this block, so
        # the cleanup below only runs on success — on failure
        # the intermediates stay for inspection, as the
        # failure message says.
        try:
            size = out_path.stat().st_size
            with open(out_path, "rb") as fh:
                magic = fh.read(4)
            if size <= 0 or magic != b"GGUF":
                return _fail(args.result,
                             "The quantizer finished but the "
                             "result is not a GGUF brain. The "
                             "merged model is still at %s — "
                             "nothing was deleted." % merged_dir)
            sha = _sha256(out_path)
        except OSError:
            return _fail(args.result,
                         "I could not read the exported brain at "
                         "%s." % out_path)
    try:
        shutil.rmtree(merged_dir, ignore_errors=True)
        f16_path.unlink(missing_ok=True)
    except OSError:
        pass
    return _ok(args.result, out_path, sha, size, quant)


if __name__ == "__main__":
    sys.exit(main())
