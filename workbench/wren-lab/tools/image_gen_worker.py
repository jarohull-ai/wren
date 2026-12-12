"""One-shot picture worker (V38, Nov 21).

Run as ``python -m tools.image_gen_worker <job.json>`` by
ImageRunner.generate() — never by hand. It loads the picture
pipeline, makes ONE picture, saves it, and exits. It exists so
a stuck picture can be killed: the parent waits with a time
limit and SIGKILLs the whole process group when the worker
does not finish (see _run_worker in tools/image_gen.py). A
torch call that hangs inside this process dies with it, which
is the whole point — in-process, the same hang sat at 100%
CPU forever (the fp16 VAE decode that froze the friend's PC).

The job file is JSON: {model_dir, variant_key, prompt, seed,
size, steps, guidance, output_path}. The worker prints exactly
ONE line to stdout — a JSON object, {"ok": true, "path": ...,
"seconds": ...} or {"ok": false, "error": ...} — and nothing
else; every log, warning, and traceback goes to stderr, so the
parent can always parse the stdout line. The seed / device /
inference_mode logic mirrors ImageRunner.generate() exactly.
"""

import contextlib
import json
import os
import sys
import time
from pathlib import Path


def main(argv):
    if len(argv) < 2:
        print(json.dumps({"ok": False,
                          "error": "No job file given to the picture "
                                   "worker — no picture was made."}),
              flush=True)
        return 2
    job_path = argv[1]
    try:
        job = json.loads(Path(job_path).read_text())
    except Exception as exc:
        print(json.dumps({"ok": False,
                          "error": "The picture job file could not be "
                                   f"read ({exc.__class__.__name__}: "
                                   f"{exc}) — no picture was made."}),
              flush=True)
        return 2
    t0 = time.perf_counter()
    try:
        from tools.image_gen import _picture_device, \
            _real_pipeline_factory
        pipe = _real_pipeline_factory(job["model_dir"],
                                      job.get("variant_key"))
        kwargs = {"prompt": job["prompt"],
                  "num_inference_steps": int(job["steps"]),
                  "guidance_scale": float(job["guidance"])}
        if job.get("seed") is not None:
            try:
                import torch
                # Same rule as generate(): the generator must live
                # on the same device as the pipeline.
                _gen_device, _ = _picture_device()
                kwargs["generator"] = torch.Generator(
                    _gen_device).manual_seed(int(job["seed"]))
            except Exception:
                pass  # seed is a nicety, never a failure
        try:
            import torch as _torch
            _no_grad = _torch.inference_mode()
        except Exception:
            _no_grad = contextlib.nullcontext()
        with _no_grad:
            result = pipe(**kwargs)
        image = result.images[0]
        size = int(job["size"])
        if (image.width, image.height) != (size, size):
            image = image.resize((size, size))
        out = Path(job["output_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        # Save to a temp sibling, then rename: a worker killed
        # mid-save (timeout) must never leave a half-written
        # PNG at the final path.
        tmp = out.with_name(out.name + ".tmp")
        image.save(str(tmp), format="PNG")
        os.replace(tmp, out)
        seconds = time.perf_counter() - t0
        print(json.dumps({"ok": True, "path": str(out),
                          "seconds": seconds}), flush=True)
        return 0
    except Exception as exc:
        # The traceback goes to stderr (the parent keeps it as
        # the error detail); stdout carries only the JSON line.
        import traceback
        traceback.print_exc()
        print(json.dumps({"ok": False,
                          "error": f"Picture generation failed "
                                   f"({exc.__class__.__name__}: {exc}) "
                                   "— no picture was made."}),
              flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
