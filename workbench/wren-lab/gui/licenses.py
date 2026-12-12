"""Licenses for the Licenses tab (V40.7).

Wren's own license is MIT, Copyright (c) 2026 Bunny Xii — the
text lives in the tree root as LICENSE. The third-party list
is the inventory of code and libraries actually bundled in
this tree (bin/, vendor/, wheels/): each entry names the
component, where it lives, and its license. Short licenses
(MIT, BSD-3-Clause, HPND) are printed in full below; longer
ones (Apache-2.0, MPL-2.0, LGPL-2.1, GPL-3.0) are named with
a clear pointer to their full text, because the full text
does not ship in this tree except where noted. Nothing here
is guessed: a component is listed only when its files are in
the tree.

The model weights in models/ and the voice model in voices/
are data, not code — third-party weights distributed under
their creators' own model licences, not covered by Wren's
MIT licence. They are noted, not licensed, here.

Pure text, headless-testable: licenses_text(version) is the
whole tab, version first.
"""

WREN_COPYRIGHT = "Copyright (c) 2026 Bunny Xii"

# Fallback when main.py cannot be imported (a headless test
# building the tab without the CLI): the tab still shows the
# real version. Production reads main.VERSION.
DEFAULT_VERSION = "Wren V40.10"

# Bunny's order (V40.9): right under the version at the very
# top of the Licenses tab, the tab says what Wren is — a free
# thinking AI that makes its own decisions, use at your own risk.
FREE_THINKING_NOTICE = ("Wren is a free thinking AI. It makes its own "
                        "decisions. Use at your own risk.")

MIT_LICENSE_TEXT = """MIT License

Copyright (c) 2026 Bunny Xii

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""

BSD_3_CLAUSE_TEXT = """BSD 3-Clause License

Copyright (c) <year>, <copyright holder>
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE."""

HPND_LICENSE_TEXT = """Historical Permission Notice and Disclaimer (HPND)

Permission to use, copy, modify and distribute this software and its
documentation for any purpose and without fee is hereby granted, provided
that the above copyright notice appear in all copies and that both that
copyright notice and this permission notice appear in supporting
documentation, and that the name of the copyright holder not be used in
advertising or publicity pertaining to distribution of the software without
specific, written prior permission.

The copyright holder disclaims all warranties with regard to this software,
including all implied warranties of merchantability and fitness. In no event
shall the copyright holder be liable for any special, indirect or
consequential damages or any damages whatsoever resulting from loss of use,
data or profits, whether in an action of contract, negligence or other
tortious action, arising out of or in connection with the use or performance
of this software."""

# Full text for the short licenses above. Longer licenses are
# named with a pointer: the full text is long, and it does not
# ship in this tree except for LGPL-2.1 (see the FFmpeg entry).
LICENSE_POINTERS = {
    "Apache-2.0": ("Apache License 2.0 — full text: "
                   "https://www.apache.org/licenses/LICENSE-2.0"),
    "MPL-2.0": ("Mozilla Public License 2.0 — full text: "
                "https://www.mozilla.org/en-US/MPL/2.0/"),
    "LGPL-2.1": ("GNU Lesser General Public License 2.1 — full text: "
                 "https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html"),
    "GPL-3.0": ("GNU General Public License 3.0 — full text: "
                "https://www.gnu.org/licenses/gpl-3.0.html"),
}

LICENSE_FULL_TEXT = {
    "MIT": MIT_LICENSE_TEXT,
    "BSD-3-Clause": BSD_3_CLAUSE_TEXT,
    "HPND": HPND_LICENSE_TEXT,
}

# Each entry: the component, where it lives in this tree, and
# its license. "license" is the SPDX-style name; the text or
# pointer for it comes from LICENSE_FULL_TEXT / LICENSE_POINTERS.
THIRD_PARTY = [
    {"component": "llama.cpp (llama-server and the ggml / llama "
                  "binaries)", "where": "bin/",
     "license": "MIT"},
    {"component": "FFmpeg (ffmpeg / ffmpeg.exe binaries)",
     "where": "bin/",
     "license": "LGPL-2.1"},
    {"component": "GPT4All 2.8.2 (Python wheels)",
     "where": "vendor/gpt4all/",
     "license": "MIT"},
    {"component": "Chromium (Playwright browser build)",
     "where": "vendor/ms-playwright/chromium-1254/",
     "license": "BSD-3-Clause"},
    {"component": "FFmpeg (Playwright build — its LGPL-2.1 text "
                  "ships in the tree)",
     "where": "vendor/ms-playwright/ffmpeg-1013/ "
              "(COPYING.LGPLv2.1)",
     "license": "LGPL-2.1"},
    {"component": "NumPy", "where": "wheels/",
     "license": "BSD-3-Clause"},
    {"component": "Pillow", "where": "wheels/",
     "license": "HPND"},
    {"component": "onnxruntime", "where": "wheels/",
     "license": "MIT"},
    {"component": "requests", "where": "wheels/",
     "license": "Apache-2.0"},
    {"component": "urllib3", "where": "wheels/",
     "license": "MIT"},
    {"component": "certifi", "where": "wheels/",
     "license": "MPL-2.0"},
    {"component": "charset-normalizer", "where": "wheels/",
     "license": "MIT"},
    {"component": "idna", "where": "wheels/",
     "license": "BSD-3-Clause"},
    {"component": "cffi", "where": "wheels/",
     "license": "MIT"},
    {"component": "pycparser", "where": "wheels/",
     "license": "BSD-3-Clause"},
    {"component": "tqdm", "where": "wheels/",
     "license": "MIT"},
    {"component": "sounddevice", "where": "wheels/",
     "license": "MIT"},
    {"component": "pyttsx3", "where": "wheels/",
     "license": "MIT"},
    {"component": "vosk", "where": "wheels/",
     "license": "Apache-2.0"},
    {"component": "piper-tts", "where": "wheels/",
     "license": "GPL-3.0"},
    {"component": "protobuf", "where": "wheels/",
     "license": "BSD-3-Clause"},
    {"component": "flatbuffers", "where": "wheels/",
     "license": "Apache-2.0"},
    {"component": "packaging", "where": "wheels/",
     "license": "Apache-2.0"},
    {"component": "pathvalidate", "where": "wheels/",
     "license": "MIT"},
    {"component": "pyaudiowpatch", "where": "wheels/",
     "license": "MIT"},
]


def licenses_text(version=None):
    """The whole Licenses tab as plain text. The version is
    the very first line, so the tab always says which Wren
    these licenses belong to."""
    version = version or DEFAULT_VERSION
    lines = [version, "",
             FREE_THINKING_NOTICE, "",
             "Wren itself is MIT licensed:",
             "",
             MIT_LICENSE_TEXT,
             "",
             "Third-party code and libraries bundled with Wren:",
             ""]
    for entry in THIRD_PARTY:
        lines.append("- %s (%s): %s"
                     % (entry["component"], entry["where"],
                        entry["license"]))
    lines.append("")
    lines.append("License texts:")
    lines.append("")
    seen = []
    for entry in THIRD_PARTY:
        name = entry["license"]
        if name in seen:
            continue
        seen.append(name)
        lines.append("%s:" % name)
        lines.append("")
        if name in LICENSE_FULL_TEXT:
            lines.append(LICENSE_FULL_TEXT[name])
        else:
            lines.append(LICENSE_POINTERS[name])
        lines.append("")
    lines.append("Note: the model weights in models/ and the voice "
                 "model in voices/ are data, not code — third-party "
                 "weights distributed under their creators' own "
                 "model licences, not covered by Wren's MIT licence.")
    return "\n".join(lines)
