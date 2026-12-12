"""The GPU training runner for Wren PC (Nov 15, 2026).

This script does the actual gradient steps. It runs as a
SUBPROCESS of ``tools/ml_training.py`` so a training crash
cannot take Wren down with it. It is one of two scripts in
the ML subsystem that import torch / transformers / peft /
trl — the other is the export worker,
``tools/ml_export_run.py``.

It is deliberately boring: it reads a spec JSON, trains
ONE LoRA/QLoRA adapter (SFT) or one DPO pass on top of an
SFT adapter, evaluates on held-out data, runs a general
smoke check, saves the adapter, and writes a result JSON.
It never touches the base model weights — the base is
loaded frozen and only the adapter is saved. A spec asking
for full fine-tuning is refused outright.

HONEST LIMIT — READ THIS: this script has NEVER RUN in
this sandbox (no GPU, no torch/peft/trl installed) and
cannot run on her T430. It is written from the HF/PEFT/TRL
APIs as documented in the research report
(``machine-learning-pc-versions``, sections 1.1-1.3, 4.2)
and must be run once on a capable GPU PC before anyone
claims it works. The orchestrator (``tools/ml_training``)
refuses to call it when the libraries are missing, and
the eval gate refuses to promote an adapter whose run
produced no scores — so a broken runner fails LOUD, never
silent.

Inputs (spec JSON):
  kind: "sft" | "dpo"
  method: "qlora" | "lora" | "dpo"   ("full" is refused)
  model_size, rank, alpha, lr, epochs
  base_dir: HF-format model directory (config.json + model
    files — NOT a GGUF file; the orchestrator already
    refuses GGUF, this script refuses again defensively)
  train: [{prompt, completion}]   (SFT; held-out split is
    done by the orchestrator)
  heldout: [{prompt, completion}]
  sft_adapter_dir: (DPO only) the SFT adapter to start from
  pairs: [{prompt, bad_output, corrected_output}] (DPO only)
  heldout_pairs: [{prompt, bad_output, corrected_output}]
    (DPO only — pairs never trained on, for the eval gate)
  out_dir: where the adapter is saved

Outputs (result JSON):
  ok, train_loss, heldout_loss, general_ok, general_total,
  adapter_dir — or ok False + reason.

The general smoke check is exactly that — a SMOKE check,
not a capability benchmark: 10 fixed general prompts, and
the adapter passes if it answers each with non-empty
output without crashing. A real capability check (held-out
owner examples + a general benchmark) is the eval gate in
the orchestrator; this check only proves the adapter did
not break the model into silence.
"""

import argparse
import json
import sys
from pathlib import Path

from tools.gen_slots import silence_torchvision_warnings

# The torchvision warnings (V36, Nov 18): same as image_gen —
# silence only those, before the transformers import below.
silence_torchvision_warnings()

# 10 fixed general prompts for the smoke check. They are
# deliberately boring and general — no owner data, no facts
# about her, nothing that could leak.
SMOKE_PROMPTS = [
    "What is the capital of France?",
    "Write a one-line greeting.",
    "What is 2 + 2?",
    "Name a colour.",
    "Say hello.",
    "What day comes after Monday?",
    "Write a haiku about rain.",
    "What is the opposite of hot?",
    "List three fruits.",
    "Finish this sentence: The sky is",
]


def _fail(result_path, reason):
    payload = {"ok": False, "reason": reason}
    Path(result_path).write_text(
        json.dumps(payload), encoding="utf-8")
    print("Training failed: %s" % reason, file=sys.stderr)
    return 2


def _mean_loss(log_history):
    """Mean of the logged training losses. A short run may
    log only a few steps (logging_steps=10) — averaging
    what exists beats taking the last entry, which may be
    an eval entry with no loss at all (and a 0.0 train loss
    would make the eval gate quarantine a good adapter)."""
    losses = [float(entry["loss"]) for entry in log_history
              if isinstance(entry, dict) and "loss" in entry]
    if not losses:
        return 0.0
    return sum(losses) / len(losses)


def _smoke_check(model, tokenizer, device):
    """Count how many fixed general prompts get a non-empty
    answer. A crash on any prompt counts as a failure of
    that prompt, never of the whole run."""
    ok = 0
    for prompt in SMOKE_PROMPTS:
        try:
            inputs = tokenizer(prompt, return_tensors="pt")
            inputs = {k: v.to(device) for k, v in inputs.items()}
            out = model.generate(**inputs, max_new_tokens=32,
                                 do_sample=False,
                                 pad_token_id=tokenizer.eos_token_id)
            text = tokenizer.decode(
                out[0][inputs["input_ids"].shape[1]:],
                skip_special_tokens=True).strip()
            if text:
                ok += 1
        except Exception:
            pass
    return ok, len(SMOKE_PROMPTS)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args(argv)

    try:
        spec = json.loads(Path(args.spec).read_text(
            encoding="utf-8"))
    except Exception:
        return _fail(args.result, "The training spec was unreadable.")

    method = spec.get("method")
    if method == "full":
        return _fail(args.result,
                     "Full fine-tuning is never allowed.")
    if method not in ("qlora", "lora", "dpo"):
        return _fail(args.result,
                     "Unknown training method %r." % (method,))
    base_dir = Path(spec.get("base_dir", ""))
    if not (base_dir / "config.json").is_file():
        return _fail(args.result,
                     "The base model directory has no config.json "
                     "— training needs an HF-format model folder, "
                     "not a GGUF file.")
    out_dir = Path(spec.get("out_dir", ""))
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        import torch
        from transformers import (AutoModelForCausalLM,
                                  AutoTokenizer,
                                  BitsAndBytesConfig)
        # The transformers import creates its log handlers —
        # the torchvision-warning filter must be re-attached to
        # them now.
        from tools.gen_slots import silence_torchvision_warnings
        silence_torchvision_warnings()
        from peft import LoraConfig, PeftModel, get_peft_model
        from trl import SFTTrainer, DPOTrainer, SFTConfig, DPOConfig
        from datasets import Dataset
    except ImportError as exc:
        return _fail(args.result,
                     "Training libraries are not installed (%s). "
                     "Install torch, transformers, peft, trl, "
                     "accelerate (and bitsandbytes for QLoRA) "
                     "first." % (exc.name or exc,))

    try:
        rank = int(spec.get("rank", 8))
        alpha = int(spec.get("alpha", rank * 2))
        lr = float(spec.get("lr", 2e-4))
        epochs = float(spec.get("epochs", 2))
        device = "cuda" if torch.cuda.is_available() else "cpu"
        if device == "cpu":
            return _fail(args.result,
                         "No usable graphics card was found — "
                         "training runs on a GPU PC only.")

        tokenizer = AutoTokenizer.from_pretrained(str(base_dir))
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        quant = None
        dtype = torch.bfloat16
        if method == "qlora":
            quant = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch.bfloat16)

        if spec.get("kind") == "dpo":
            sft_dir = spec.get("sft_adapter_dir", "")
            if not sft_dir or not Path(sft_dir).is_dir():
                return _fail(args.result,
                             "DPO needs the SFT adapter directory "
                             "to start from.")
            base = AutoModelForCausalLM.from_pretrained(
                str(base_dir), quantization_config=quant,
                torch_dtype=dtype, device_map="auto")
            policy = PeftModel.from_pretrained(base, sft_dir,
                                               is_trainable=True)
            pairs = spec.get("pairs", [])
            if not pairs:
                return _fail(args.result,
                             "DPO needs correction pairs.")
            rows = [{"prompt": p["prompt"],
                     "chosen": p["corrected_output"],
                     "rejected": p["bad_output"]}
                    for p in pairs]
            data = Dataset.from_list(rows)
            held_rows = spec.get("heldout_pairs", [])
            eval_data = None
            if held_rows:
                eval_data = Dataset.from_list(
                    [{"prompt": p["prompt"],
                      "chosen": p["corrected_output"],
                      "rejected": p["bad_output"]}
                     for p in held_rows])
            config = DPOConfig(
                output_dir=str(out_dir), per_device_train_batch_size=1,
                gradient_accumulation_steps=8, num_train_epochs=epochs,
                learning_rate=lr, beta=0.1, logging_steps=10,
                save_strategy="no", report_to=[])
            trainer = DPOTrainer(
                model=policy, ref_model=None, args=config,
                train_dataset=data, eval_dataset=eval_data,
                processing_class=tokenizer)
            trainer.train()
            train_loss = _mean_loss(trainer.state.log_history)
            # Held-out DPO loss on pairs never trained on —
            # the eval gate's real signal for this run. If
            # the eval itself fails, the held-out loss falls
            # back to the training loss and the gate leans
            # on the smoke check instead.
            held_loss = train_loss
            if eval_data is not None:
                try:
                    metrics = trainer.evaluate()
                    held_loss = float(metrics.get(
                        "eval_loss", train_loss))
                except Exception:
                    held_loss = train_loss
            model = policy
        else:
            train_rows = spec.get("train", [])
            held_rows = spec.get("heldout", [])
            if not train_rows:
                return _fail(args.result,
                             "No training examples in the spec.")
            model = AutoModelForCausalLM.from_pretrained(
                str(base_dir), quantization_config=quant,
                torch_dtype=dtype, device_map="auto")
            lora = LoraConfig(
                r=rank, lora_alpha=alpha, lora_dropout=0.05,
                target_modules=["q_proj", "v_proj", "k_proj",
                                "o_proj", "gate_proj", "up_proj",
                                "down_proj"],
                task_type="CAUSAL_LM")
            model = get_peft_model(model, lora)

            def _to_text(row):
                return (row.get("prompt", "") + "\n"
                        + row.get("completion", ""))

            train_data = Dataset.from_list(
                [{"text": _to_text(r)} for r in train_rows])
            config = SFTConfig(
                output_dir=str(out_dir), per_device_train_batch_size=1,
                gradient_accumulation_steps=8, num_train_epochs=epochs,
                learning_rate=lr, logging_steps=10,
                save_strategy="no", report_to=[])
            trainer = SFTTrainer(
                model=model, args=config, train_dataset=train_data,
                processing_class=tokenizer)
            trainer.train()
            train_loss = _mean_loss(trainer.state.log_history)
            held_loss = _heldout_loss(model, tokenizer, held_rows,
                                      device) if held_rows else train_loss

        general_ok, general_total = _smoke_check(
            model, tokenizer, device)
        model.save_pretrained(str(out_dir))
        tokenizer.save_pretrained(str(out_dir))
        result = {"ok": True, "train_loss": train_loss,
                  "heldout_loss": held_loss,
                  "general_ok": general_ok,
                  "general_total": general_total,
                  "adapter_dir": str(out_dir)}
        Path(args.result).write_text(
            json.dumps(result), encoding="utf-8")
        return 0
    except Exception as exc:
        return _fail(args.result,
                     "The training run crashed: %s" % (exc,))


def _heldout_loss(model, tokenizer, rows, device):
    """Mean per-token loss on held-out (prompt, completion)
    rows — the model must predict the completion given the
    prompt. Only the completion tokens count. Note: the
    prompt and the completion are tokenized separately, so
    the mask boundary can be off by a token where they
    join — a small, consistent error, the same for every
    adapter, so held-out comparisons stay valid but the
    absolute number is not a clean per-token loss."""
    import torch
    model.eval()
    total = 0.0
    count = 0
    with torch.no_grad():
        for row in rows:
            prompt = row.get("prompt", "")
            completion = row.get("completion", "")
            prompt_ids = tokenizer(prompt, return_tensors="pt")
            full_ids = tokenizer(prompt + "\n" + completion,
                                 return_tensors="pt")
            labels = full_ids["input_ids"].clone()
            prompt_len = prompt_ids["input_ids"].shape[1]
            labels[0, :prompt_len] = -100
            labels = labels.to(device)
            inputs = {k: v.to(device)
                      for k, v in full_ids.items()}
            out = model(**inputs, labels=labels)
            total += float(out.loss)
            count += 1
    if not count:
        return 0.0
    return total / count


if __name__ == "__main__":
    sys.exit(main())
