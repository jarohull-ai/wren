"""Shared valid fake GGUF writer for the logic tests (V32).

The picker/routing/slots tests prove LOGIC — picks, routes,
RAM shapes — not that a multi-GB model loads, so they use
fake model files. Until V32 the fakes were header stubs
("GGUF" + counts, truncated to size): route() only read magic
+ counts, so they routed. V32's launch verdict (whole header,
tail, fingerprint) is now the routing verdict too, so a stub
no longer routes — these fakes are REAL valid GGUFs instead:
a well-formed header (general.architecture), one Q4_K tensor
whose element count is the model's real measured parameter
count, and a file size that fits the tensor's data (sparse —
truncate is free, so no disk is used). The measured tier then
matches the chain tier, so the routing outcomes are the same
as before.

The fakes are NOT the official files (zero-filled weights), so
the fingerprint pin must be off while they are used: each test
file applies an autouse fixture that clears
tools.runner.KNOWN_MODEL_SHA256 for one test and restores it
after. The hash behaviour itself is covered in
tests/test_v32_fixes.py with the real files.
"""

import struct
from pathlib import Path

# Real measured parameter counts (tools/brain.py
# gguf_parameter_count on the dev tree's files, Nov 17 2026)
# and real file sizes — the tensor's Q4_K data must fit inside
# the file for the tail check to pass.
FAKE_PARAMS = {
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf": 8030277696,
    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf": 3212756032,
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": 1235818528,
    "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf": 7615616512,
    "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf": 7615616512,
}
FAKE_SIZES = {
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf": 4920749472,
    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf": 2019382400,
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": 807697440,
    "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf": 4683074400,
    "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf": 4683073952,
}
_Q4_K_TYPE = 12  # tools/runner.py _GGUF_TENSOR_TYPE


def make_fake_gguf(path, size_bytes=None, params=None):
    """Write a valid fake GGUF at ``path``: a well-formed
    header and one Q4_K tensor with ``params`` elements
    (default: the real count for the file's name), truncated
    (sparse) to ``size_bytes`` (default: the real size for the
    name). The tensor data is zeros — the tail check only
    checks the data ends inside the file, never reads it.
    Returns the path."""
    name = Path(path).name
    if params is None:
        params = FAKE_PARAMS.get(name, 1_000_000)
    if size_bytes is None:
        size_bytes = FAKE_SIZES.get(name, 1024 * 1024)
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<I", 3)      # version
    data += struct.pack("<Q", 1)      # tensor count
    data += struct.pack("<Q", 1)      # metadata kv count
    key = b"general.architecture"
    data += struct.pack("<Q", len(key))
    data += key
    data += struct.pack("<I", 8)      # string
    data += struct.pack("<Q", 5)
    data += b"llama"
    tname = b"token_embd.weight"
    data += struct.pack("<Q", len(tname))
    data += tname
    data += struct.pack("<I", 1)      # one dimension
    data += struct.pack("<Q", params)
    data += struct.pack("<I", _Q4_K_TYPE)
    data += struct.pack("<Q", 0)      # offset
    pad = (-len(data)) % 32
    data += b"\x00" * pad
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(bytes(data))
        f.truncate(size_bytes)
    return Path(path)
