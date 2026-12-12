# Python 3.13 wheels (V33) — verified, not yet wired in

Status, 2026-11-17: a Python 3.13 wheel set EXISTS, at the same
versions V32 ships for Python 3.12, and every file below was
downloaded from PyPI and checked against the SHA-256 PyPI
published for it (name, version, size, sha256 — all verified
2026-11-17 from the PyPI JSON API, `https://pypi.org/pypi/
<package>/<version>/json`). The 11 platform-specific wheels
are vendored in this tree under `wheels/cp313-win/` and
`wheels/cp313-linux/`.

## What is wired in (V33) and what is NOT done yet

- **The installer uses these wheels now (V33, install.py).**
  `TESTED_PY_MAX` is (3, 13); `_wheels_dir_for_version()` maps
  3.12 to `wheels/win` / `wheels/linux` and 3.13 to
  `wheels/cp313-win` / `wheels/cp313-linux`. `_ensure_pillow`
  installs Pillow from the version folder; `_install_voice_wheels`
  passes BOTH the cp313 folder and the 3.12 folder as
  `--find-links` on 3.13, so pip finds the platform wheels and
  the shared version-agnostic wheels offline. Any other Python
  gets the plain "built for Python 3.12 and 3.13" message.
  Proven by tests/test_auto_install.py (3.13 Pillow install,
  3.13 voice install with both folders, unsupported-version
  message).
- **No Python 3.13 end-to-end install was tested.** Python 3.13
  does not exist in this sandbox (only Python 3.12.3; no
  `python3.13` binary, no uv/conda, nothing installable from
  apt), so the 3.13 install could not be run here at all. Do
  not claim it works until a real Python 3.13 machine runs
  `install.py` end to end.
- **The pack script ships them now (V33, package_wren_v33.py).**
  The cp313 folders are copied from the tree's `wheels/` and
  each wheel is SHA-256-checked against this file's table
  before it goes into the zip (10 wheels in the V33 zip).

## The vendored cp313 wheels (V32 versions)

Same versions V32 ships for cp312: numpy 2.2.6, onnxruntime
1.22.0, Pillow 12.2.0, cffi 2.1.1, charset-normalizer 3.5.2.
(The free-threaded `cp313t` builds are NOT vendored — Wren
runs plain CPython, never the free-threaded build.)

### Windows (`wheels/cp313-win/`)

| File | Bytes | SHA-256 |
|---|---|---|
| `numpy-2.2.6-cp313-cp313-win_amd64.whl` | 12610885 | `b0544343a702fa80c95ad5d3d608ea3599dd54d4632df855e4c8d24eb6ecfa1c` |
| `onnxruntime-1.22.0-cp313-cp313-win_amd64.whl` | 12691777 | `5a31d84ef82b4b05d794a4ce8ba37b0d9deb768fd580e36e17b39e0b4840253b` |
| `pillow-12.2.0-cp313-cp313-win_amd64.whl` | 7081266 | `390ede346628ccc626e5730107cde16c42d3836b89662a115a921f28440e6a3b` |
| `cffi-2.1.1-cp313-cp313-win_amd64.whl` | 185688 | `1aa5645c30469b09530c4ebca77ebf8f17618293c58f8549cb1a543a50236e7d` |
| `charset_normalizer-3.5.2-cp313-cp313-win_amd64.whl` | 206489 | `78456a747de8dc58360ffa581f30a002baf5aa28cb262536545e91f113ed7639` |
| `pyaudiowpatch-0.2.12.9-cp313-cp313-win_amd64.whl` | 100127 | `aaa847f5f76e11b42242b51293d872f811ab8925146c34ca79f21c9b18bda551` |

### Linux (`wheels/cp313-linux/`)

| File | Bytes | SHA-256 |
|---|---|---|
| `numpy-2.2.6-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl` | 16526072 | `1bc23a79bfabc5d056d106f9befb8d50c31ced2fbc70eedb8155aec74a45798f` |
| `onnxruntime-1.22.0-cp313-cp313-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl` | 16406707 | `9fe45ee3e756300fccfd8d61b91129a121d3d80e9d38e01f03ff1295badc32b8` |
| `pillow-12.2.0-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` | 8090669 | `03f6fab9219220f041c74aeaa2939ff0062bd5c364ba9ce037197f4c6d498cd9` |
| `cffi-2.1.1-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` | 221824 | `a931079504ecc49efed7744c476a5c343a92fabf66dec2db95edb1b2fdc770e2` |
| `charset_normalizer-3.5.2-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 254660 | `7218e8f32b0956cfcd048fd42d9d5779809745ca1d86113ca56f66e7ae1549c4` |

## Shared with the cp312 set — no new file needed

These V32 files work on Python 3.13 unchanged, so the cp313
set reuses the shipped files as-is (same filename, same
bytes, same hash — they are already in the shipped zip):

- `piper_tts-1.8.0-cp39-abi3-*.whl` — stable ABI (`abi3`),
  installs on 3.13. Linux 34131442 bytes, SHA-256
  `25b4d3f31ff70c8fa7151908e00aaa5650cbdf16bca8fcf21299f3941b89a7d3`;
  Windows 34119688 bytes, SHA-256
  `5da9bfdb05dfe15da3536859d422e605483ffa6d2b3ec2c5b9593bae6b5aa6a4`.
- `vosk-0.3.45-py3-none-*.whl` — version-agnostic (`py3-none`).
  Linux 7173758 bytes, SHA-256
  `25e025093c4399d7278f543568ed8cc5460ac3a4bf48c23673ace1e25d26619f`;
  Windows 13997596 bytes, SHA-256
  `6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac`.
- `sounddevice-0.5.6-py3-none-any.whl` (32793 bytes, SHA-256
  `de099612311ad81e55d31ccbd83f43ea6bf4d87b48f9b6ea55a1fbcde0eee4e0`)
  and `sounddevice-0.5.6-py3-none-win_amd64.whl` (1009630
  bytes, SHA-256
  `7f4162f514f007b0bf25a3ccfed3f1705bc2ec311888a90232729eec4f57a4f4`).
- `pyttsx3-2.99-py3-none-any.whl` (32157 bytes, SHA-256
  `ff3e4ff756c24d72b9f3f2f304e0edaafd0f58adb0e6f4b90d930440cda8b207`),
  `requests-2.34.2-py3-none-any.whl` (73075 bytes, SHA-256
  `2a0d60c172f83ac6ab31e4554906c0f3b3588d37b5cb939b1c061f4907e278e0`),
  and the other `py3-none` helpers (`certifi`, `idna`,
  `urllib3`, `srt`, `tqdm`, `pycparser`).
- `pyaudiowpatch-0.2.12.9-cp313-cp313-win_amd64.whl` (100127
  bytes, SHA-256
  `aaa847f5f76e11b42242b51293d872f811ab8925146c34ca79f21c9b18bda551`)
  — the cp313 build is ALREADY in the shipped V32 zip
  (Windows only; there is no Linux PyAudioWPatch).
- `sherpa-onnx` (voice separation) is not vendored in V32 and
  is not vendored here either — it installs from pip. Its
  latest release, 2.0.1, ships cp313 wheels for both
  platforms, so it does not block a 3.13 install.
- `gpt4all` 2.8.2 is `py3-none` (one wheel per platform, no
  cp tag) and installs on 3.13; its hashes are pinned in
  `tools/auto_install.py` (`GPT4ALL_WHEELS`).

Nothing in the voice set is missing for Python 3.13 at the
V32 versions. (At the newest versions — numpy 2.5.5,
onnxruntime 1.32.0, Pillow 13.0.0 — cp313 wheels also exist;
the set above sticks to the V32 versions on purpose, so a
3.13 install runs the same code the 3.12 install was tested
with.)

## Where the 34 V32 wheels come from

The tree's `wheels/` folder holds only the 2 Pillow wheels —
it is NOT the pack source. The shipped V32 zip's 34 wheels
(15 Linux + 19 Windows) come from
`/home/hatch/workspace/wren-v28-staging/wheels/`, copied by
the pack script `~/workspace/package_wren_v32.py`
(`WHEELS_SRC`), md5-verified file by file against the V31
zip (`~/workspace/your_files/wren-v31-pc.zip`) before they
are bundled. The set is the same one V28–V31 shipped: numpy
2.2.6, onnxruntime 1.22.0, Pillow 12.2.0, piper-tts 1.8.0,
vosk 0.3.45, sounddevice 0.5.6, pyttsx3 2.99, requests
2.34.2, PyAudioWPatch 0.2.12.9 (Windows, cp310–cp313 builds),
plus the helpers certifi, cffi 2.1.1, charset-normalizer
3.5.2, idna, pycparser, srt, tqdm, urllib3, websockets (in
the v10 source set). The pack step depends on that staging
folder, not on this tree — that is why the tree only ever
held the Pillow wheels, and why the cp313 folders above need
a pack-script change before they ship.
