#!/bin/bash
# Install the local brain runner (llama.cpp, pinned v0.8.0, CPU only).
# Zero cost, no account, no daemon. Run once; it copies llama-server
# into this folder's bin/ so the Helper finds it without PATH tricks.
# If a build fails, stop and report the error — do not silently
# fall back to a cloud model or a fake reply.
# The graphics-card build does NOT come from this script: on a
# machine with a usable card the installer fetches the CUDA/Vulkan
# release package into bin/gpu/ instead (tools/auto_install.py,
# install_gpu_runner) — this script stays CPU-only on purpose.
# Two CPU runners are built from the same pinned source:
#   bin/llama-server — the fast runner, tuned to the machine it
#     was built on (the one Wren tries first);
#   bin/llama-server-generic — the plain runner, built for SSE4.2
#     only, so it runs on any CPU (the fallback when the fast
#     runner dies on an instruction the chip cannot run — see
#     tools/hardware.py). Each is built only when it is missing,
#     so re-running the script after one runner is already there
#     just builds the other one.
# Both are built WITHOUT the embedded web UI
# (-DLLAMA_USE_PREBUILT_UI=OFF): Wren never uses the server's
# web UI, only its API — and v0.8.0's UI check demands the old
# UI layout (bundle + workbox files) while the bucket's current
# UI no longer ships them, so a build with the UI cannot finish
# today (the pinned UI version, b1, is gone from the bucket and
# "latest" fails the frozen check).
set -e
cd "$(dirname "$0")/.."
if ! command -v cmake >/dev/null || ! command -v git >/dev/null; then
  echo "Need cmake and git first. See README.md."; exit 1
fi
if [ -x bin/llama-server ] && [ -x bin/llama-server-generic ]; then
  echo "Both runners already present:"
  bin/llama-server --version
  bin/llama-server-generic --version
  exit 0
fi
rm -rf /tmp/llama.cpp
git clone --branch v0.8.0 --depth 1 https://github.com/ggml-org/llama.cpp.git /tmp/llama.cpp
# Pin the v0.8.0 commit (V32): a tag can be re-pointed, and a
# source build from a different commit is a different runner.
# Verified Nov 17 2026: v0.8.0 is commit
# 8642541b255bfb5dc39cd351a178be09013a55d6.
EXPECTED_COMMIT="8642541b255bfb5dc39cd351a178be09013a55d6"
ACTUAL_COMMIT="$(git -C /tmp/llama.cpp rev-parse HEAD)"
if [ "$ACTUAL_COMMIT" != "$EXPECTED_COMMIT" ]; then
  echo "The v0.8.0 checkout is not the pinned commit ($ACTUAL_COMMIT, expected $EXPECTED_COMMIT) — the runner was not built. Try again later, or get a runner by hand (see INSTALL-README.md, 'The runner')."
  exit 1
fi
# nproc is GNU-only (missing on macOS); sysctl is the macOS
# count; 2 is the last resort. An empty -j is tolerated by
# current CMake, but a real count is what is meant.
JOBS="$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)"
mkdir -p bin
if [ ! -x bin/llama-server ]; then
  cmake -S /tmp/llama.cpp -B /tmp/llama.cpp/build -DBUILD_SHARED_LIBS=OFF -DLLAMA_USE_PREBUILT_UI=OFF
  cmake --build /tmp/llama.cpp/build --config Release -j "$JOBS" --target llama-server
  cp /tmp/llama.cpp/build/bin/llama-server bin/llama-server
  echo "Installed fast runner:"; bin/llama-server --version
fi
if [ ! -x bin/llama-server-generic ]; then
  cmake -S /tmp/llama.cpp -B /tmp/llama.cpp/build-generic -DBUILD_SHARED_LIBS=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DGGML_NATIVE=OFF -DGGML_SSE42=ON -DGGML_AVX=OFF -DGGML_AVX2=OFF -DGGML_AVX_VNNI=OFF -DGGML_AVX512=OFF -DGGML_AVX512_VBMI=OFF -DGGML_AVX512_VNNI=OFF -DGGML_AVX512_BF16=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF -DGGML_BMI2=OFF
  cmake --build /tmp/llama.cpp/build-generic --config Release -j "$JOBS" --target llama-server
  cp /tmp/llama.cpp/build-generic/bin/llama-server bin/llama-server-generic
  echo "Installed plain runner:"; bin/llama-server-generic --version
fi
echo "Next: download one GGUF into models/ (see MODEL_GUIDE.md), then:"
echo "  python3 main.py brain status"
echo "  python3 main.py brain generate --task chat --text 'hello'"
