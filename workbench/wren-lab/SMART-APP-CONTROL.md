# Windows Smart App Control and Wren

Smart App Control (SAC) is a Windows 11 feature that refuses to run
programs it does not trust. It is on by default on a fresh Windows 11
install. When it blocks Wren's brain runner, the runner stops before
it can say anything — Wren reports it as "Windows Smart App Control
blocked the runner" (exit code 0xC0E90002), or as "Windows would not
start the runner at all (access denied)".

## Why it blocks Wren

Only `llama-server.exe` itself is signed. The helper files beside it
(the ggml/llama libraries, `libomp140`, the CUDA/Vulkan libraries)
are not signed, and Smart App Control blocks unsigned programs. The
runner is fine — the signature is the problem, not the code.

## The fix

Turn Smart App Control off:

1. Open **Windows Security** > **App & browser control** >
   **Smart App Control**.
2. Choose **Off**.
3. Try Wren again.

## The warning that matters

**Once Smart App Control is off, it cannot be turned back on without
reinstalling Windows.** That is Microsoft's rule, not Wren's. Decide
knowing that: turning it off is permanent for that Windows install.

## If you would rather keep it on

Run the installer again and pick **GPT4All** instead of llama. GPT4All
runs inside Python, so Smart App Control does not block it the same
way. It is the runner made for older computers too (like a ThinkPad
T430 without AVX2).

## How to tell it is Smart App Control and not something else

- Wren says "Smart App Control blocked the runner", or the runner
  fails to start at all with "access denied".
- The server log is empty — the runner never got far enough to write
  anything.
- Windows Security > Protection history may show the block.

Defender can also block a freshly downloaded runner (see
INSTALL-README.md for the Defender exclusion). If the message names
Defender instead, follow that fix — the two blocks look alike from
the outside, and Wren names the one it can tell apart.
