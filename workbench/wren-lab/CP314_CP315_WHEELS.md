# Python 3.14/3.15 wheels (V36) — verified, wired in

Status, 2026-11-18: for Python 3.14 and 3.15, only TWO of the
voice packages' pinned versions have wheels on PyPI at all —
cffi 2.1.1 and charset_normalizer 3.5.2 (the same versions V32
ships for Python 3.12). Every file below was downloaded from
PyPI and checked against the SHA-256 PyPI published for it
(name, version, size, sha256 — all verified 2026-11-18 from
the PyPI JSON API, `https://pypi.org/pypi/<package>/<version>/json`).
The 8 wheels are vendored in this tree under `wheels/cp314-win/`,
`wheels/cp314-linux/`, `wheels/cp315-win/` and `wheels/cp315-linux/`
(next to the Pillow wheels there). The free-threaded `cp314t` /
`cp315t` builds are NOT bundled — Wren uses regular Python.

## V40.1 update (Nov 24, 2026) — 3.14 complete, 3.15 still missing onnxruntime

PyPI has since published cp314 wheels for the newest numpy
and onnxruntime, and they are now bundled (verified against
the SHA-256 PyPI published for them, same as the V36 wheels
— see the table below):

- **3.14 is now complete offline**: `wheels/cp314-win/` and
  `wheels/cp314-linux/` hold numpy 2.5.5 and onnxruntime
  (1.32.0 Windows, 1.28.0 Linux), and the version-agnostic
  voice wheels still come shared from the 3.12 folders.
- **3.15 has numpy 2.5.5 bundled** (both platforms) but
  **onnxruntime still has no cp315 wheel on PyPI at all**
  (checked Nov 24, 2026 — neither 1.32.0 nor any older
  release), so piper-tts cannot install offline on 3.15;
  the installer says so plainly and to run it again when a
  wheel is released. A 3.15 install gets 6 of 7 voice
  packages offline.

## What has no wheel at the pinned version (and what happens)

- **numpy 2.2.6 and onnxruntime 1.22.0 have NO cp314 or cp315
  wheels on PyPI** (checked 2026-11-18 — the newest numpy with
  cp314/cp315 wheels is 2.5.5, the newest onnxruntime with a
  cp314 wheel is 1.32.0, and neither has a cp315 wheel yet for
  onnxruntime). (V40.1, Nov 24, 2026: superseded in part — the
  newest versions are now bundled for 3.14 and numpy for 3.15;
  see the update above. Only onnxruntime on 3.15 is still
  missing.) So nothing is bundled for them, and the
  installer downloads them from PyPI automatically when the
  owner says yes to the voice packages — pip then picks the
  newest version with a wheel for that Python. A 3.14/3.15
  install therefore gets newer numpy/onnxruntime than a
  3.12/3.13 install (2.2.6 / 1.22.0 there). That skew is
  honest, not a bug — the versions are whatever PyPI has for
  that Python — and the installer says so plainly if it
  cannot get them.
- **vosk, sounddevice, piper-tts, pyttsx3, requests** need no
  version-specific wheel at all (`py3-none` / `cp39-abi3`) —
  they are shared from the 3.12 folder, exactly as 3.13 does.

## What is wired in (V36)

- **The installer uses these wheels now (V36, install.py).**
  `_wheels_dir_for_version()` maps 3.14 to `wheels/cp314-win` /
  `wheels/cp314-linux` and 3.15 to `wheels/cp315-win` /
  `wheels/cp315-linux`. `_install_voice_wheels` passes BOTH the
  version folder and the 3.12 folder as `--find-links` on
  3.14/3.15, so pip finds the platform wheels and the shared
  version-agnostic wheels offline — and when a wheel is missing
  for that Python (numpy, onnxruntime), it downloads from PyPI
  automatically instead of just giving a pip command. A PyPI
  failure says why in plain words and what to do; Wren still
  works without the voice packages.
- **No Python 3.14/3.15 end-to-end install was tested.** No
  3.14 or 3.15 interpreter exists in this sandbox (only Python
  3.12.3), so the install could not be run here at all. Do not
  claim it works until a real Python 3.14/3.15 machine runs
  it. What IS proven here: the wheel files' SHA-256 against
  PyPI, the installer logic in tests, and the PyPI fallback
  path with a fake pip.

## The wheels

| File | Size (bytes) | SHA-256 (PyPI-published) |
|---|---|---|
| `cffi-2.1.1-cp314-cp314-win_amd64.whl` | 187949 | `3222ba5d678f80a030e6afbcc33dc1ae5cb45facabb61cee2c7016b8432fde48` |
| `charset_normalizer-3.5.2-cp314-cp314-win_amd64.whl` | 210965 | `e4e81e09c1578b8df602e3db08b0b3ea0a6947ad612f52bf8dc5ea8d47691f0c` |
| `cffi-2.1.1-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` | 221525 | `b0431303acaea1089ad4b3e9ce4e6518193def1118d4073ca848635ee4ea2e96` |
| `charset_normalizer-3.5.2-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 255056 | `34276fd796040bf0993ab33a369aa572e6979c7aab225a88893667ad8eac8f7a` |
| `cffi-2.1.1-cp315-cp315-win_amd64.whl` | 187897 | `e6e8cff14d6fb0be70a09c0bdc58096f501952d04624ebf867e0e56da2df8960` |
| `charset_normalizer-3.5.2-cp315-cp315-win_amd64.whl` | 210858 | `89b53f3cda69831909888e0494f4fa0bcd3537e3e138dabeb620bd6ad946bae8` |
| `cffi-2.1.1-cp315-cp315-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` | 221630 | `aeae0e330c9f6acd681f647d46cefd30c29f93e3392882e792e82080c9691399` |
| `charset_normalizer-3.5.2-cp315-cp315-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 257336 | `3df041de8887954562c9b261cba85ca0e9ded74048daf125f45edcfaa4832229` |
| `numpy-2.5.5-cp314-cp314-win_amd64.whl` | 12710543 | `20145b11776d2f7570cd61351b156a51d3a341822282095baa819d87272bc710` |
| `onnxruntime-1.32.0-cp314-cp314-win_amd64.whl` | 17123630 | `2b08ee990d00ab2ee129c5e039f7339963335a4d76f5bd22bfb4f896ae1cec0a` |
| `numpy-2.5.5-cp314-cp314-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl` | 15718051 | `c48960d420e90cf305cb1fde0d4e6082cc90512cda87a9acf0b6e04e91cf4abe` |
| `onnxruntime-1.28.0-cp314-cp314-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl` | 19214924 | `6afdc83f1317c136e92fc29f5ee9f058de59d87c0b22cee3fdbfbaa0ccc2098a` |
| `numpy-2.5.5-cp315-cp315-win_amd64.whl` | 12710024 | `ae9cfe4e985139c5f2db69d4310de7348bd0abc02cfdc06991c4419065f6fdca` |
| `numpy-2.5.5-cp315-cp315-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl` | 15713633 | `9c3e1ac3cd5d3329f4d38709ff4c21f0621bbe8779c094d6de8ec8347246fcdc` |

## V36: the voice wheels now fall back to PyPI (Nov 18, 2026)

`_install_voice_wheels` (install.py) no longer stops at a pip
command when no bundled wheel matches. WHEELED_PY covers
(3, 14) and (3, 15) now, and the install tries the bundled
wheels first (both folders as --find-links on 3.13+, so the
version-agnostic wheels are shared with the 3.12 folders),
then downloads the set from PyPI on its own, one package at
a time, and says so plainly. A package PyPI has no wheel for
yet is skipped with its name in the message and the rest
still install — on Python 3.15 that is onnxruntime (no cp315
wheel at 1.22.0; 1.32.0 has cp314 only), so a 3.15 install
gets 6 of 7 voice packages and says plainly that onnxruntime
stayed off. `_say_python_future_warning` no longer tells
anyone to go back to an old Python — it points at the PyPI
fallback instead. TESTED_PY_MAX stays (3, 13): that is what
was tested, and no 3.14/3.15 interpreter exists in this
sandbox, so no end-to-end install on a new Python has been
run here.
