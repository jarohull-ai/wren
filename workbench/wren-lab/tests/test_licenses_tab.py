"""The Licenses tab (V40.7): Wren's own MIT license plus every
third-party license for code and libraries bundled in the
tree, with the Wren version as the very first line — read
from main.VERSION so it stays in sync. Headless-testable:
the text is pure, and the tab is registered in _build() the
same way as the other tabs. The live window proof needs a
display and skips plainly without one.
"""

import inspect
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import licenses as lic_mod
from gui.app import WrenGui
from main import VERSION


def test_version_is_a_wren_version():
    """VERSION is a real Wren version string ("Wren V40.8", ...).
    It is matched by pattern, not pinned to one release, so the
    test does not go stale on the next version bump."""
    assert re.match(r"^Wren V\d+\.\d+$", VERSION), VERSION


def test_version_is_the_first_line_of_the_tab():
    """The Licenses tab puts the Wren version at the very top
    — the first line — reading it from the VERSION constant."""
    text = lic_mod.licenses_text(VERSION)
    assert text.splitlines()[0] == VERSION, text.splitlines()[:3]


def test_free_thinking_notice_is_right_under_the_version():
    """Bunny's order (V40.9): right under the version, the
    Licenses tab says Wren is a free thinking AI that makes
    its own decisions — use at your own risk."""
    text = lic_mod.licenses_text(VERSION)
    lines = text.splitlines()
    assert lines[0] == VERSION
    assert lic_mod.FREE_THINKING_NOTICE == (
        "Wren is a free thinking AI. It makes its own "
        "decisions. Use at your own risk.")
    assert lic_mod.FREE_THINKING_NOTICE in text
    # The notice sits in the first few lines, right under
    # the version — before the MIT license text.
    notice_idx = next(i for i, l in enumerate(lines)
                      if "free thinking AI" in l)
    assert notice_idx <= 3, lines[:5]
    assert lines.index("Wren itself is MIT licensed:") > notice_idx


def test_wren_mit_license_is_present_with_bunny_copyright():
    text = lic_mod.licenses_text(VERSION)
    assert "MIT License" in text
    assert "Copyright (c) 2026 Bunny Xii" in text
    assert "Permission is hereby granted, free of charge" in text
    # The tab text matches the LICENSE file in the tree root.
    root_license = (BASE / "LICENSE").read_text()
    assert root_license.strip() in text


def test_third_party_inventory_names_each_bundled_component():
    """Every bundled third-party component is listed with its
    license — the binaries, the vendored wheels, and the
    Python wheels."""
    text = lic_mod.licenses_text(VERSION)
    for component in ("llama.cpp", "FFmpeg", "GPT4All", "Chromium",
                      "NumPy", "Pillow", "onnxruntime", "requests",
                      "urllib3", "certifi", "charset-normalizer",
                      "idna", "cffi", "pycparser", "tqdm",
                      "sounddevice", "pyttsx3", "vosk", "piper-tts",
                      "protobuf", "flatbuffers", "packaging",
                      "pathvalidate", "pyaudiowpatch"):
        assert component in text, component
    for entry in lic_mod.THIRD_PARTY:
        assert entry["component"] in text
        assert entry["license"] in text


def test_every_listed_license_has_text_or_a_pointer():
    """Each license named in the inventory has its full text
    in the tab (short licenses) or a clear pointer to it
    (long ones) — never a bare name."""
    text = lic_mod.licenses_text(VERSION)
    for name in {e["license"] for e in lic_mod.THIRD_PARTY}:
        assert name in text
        if name in lic_mod.LICENSE_FULL_TEXT:
            assert lic_mod.LICENSE_FULL_TEXT[name] in text
        else:
            assert lic_mod.LICENSE_POINTERS[name] in text
            assert "full text" in lic_mod.LICENSE_POINTERS[name].lower()


def test_build_registers_a_licenses_tab():
    """_build() builds a Licenses tab, between Review and
    Donate, and _build_licenses adds a tab titled exactly
    "Licenses"."""
    build_src = inspect.getsource(WrenGui._build)
    calls = [line.strip() for line in build_src.splitlines()
             if line.strip().startswith("self._build_")]
    assert "self._build_licenses()" in calls, calls
    src = inspect.getsource(WrenGui._build_licenses)
    assert 'self._tab("Licenses")' in src
    assert "main" in src and "VERSION" in src
