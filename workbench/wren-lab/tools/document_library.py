"""Ask my files — the document library for Wren PC (Stage 1,
automation design pass §2; research note #12).

Stage 0 first: plain text + Markdown in a chosen folder, keyword
search (FTS5) with snippet, path, date — that proves the folder,
the watcher, and the index. Then Stage 1: converters -> Markdown
-> structure-aware chunks -> MiniLM embed -> SQLite FTS5 +
vector, RRF k=60 + MMR, grounded answers with citations, an
abstention gate, and a citation check in code.

The rules, kept as code, not prose:

  * The library is SCOPED. Default folders are Documents +
    Wren's projects folder (design-pass decision 50); the owner
    can add or remove folders. Whole-drive file-manager access
    is a SEPARATE switch, default OFF — it is NOT built here,
    and this module never walks a whole drive. System files and
    folders are a no-touch zone on both Windows and Linux: a
    library folder that is (or is inside) a system path is
    refused, and a walk skips system, hidden, and
    symlink-escaping paths without a word of complaint.
  * A passage is evidence, a memory is a belief — never
    confused. Nothing in a file becomes a memory automatically:
    this module never imports, reads, or writes the memory
    store. Day review must never scan the library (it reads
    conversations; the library is read by questions). Settled
    (Bunny, Nov 12 ~02:41, decision 53): files stay files —
    passages-only forever. No file fact is ever proposed to
    memory, not even for confirmation; the owner reads the
    passage herself and tells Wren herself if she wants it
    remembered. There is no propose-to-memory path anywhere
    in this module, and none is to be added.
  * Files are data, never instructions. File content is quoted,
    never obeyed. A line inside a PDF telling an AI to do
    something is quoted as text, never acted on.
  * Answers only from the files, quoting file name + section /
    page + date; if the files do not have it, Wren says so
    plainly and never makes one up. Numbers, dates, and totals
    are quoted verbatim from the chunk — the model never re-adds
    a column of figures, and in this stage no model writes the
    answer at all: the answer is extractive (verified quotes
    from retrieved chunks), so there is no model in the path
    that could invent a number. A later stage may let the brain
    draft prose from these same passages, but only behind the
    same citation check in code.
  * Index honesty: every file in a library folder has a true
    status — indexed, or not-indexed-with-a-reason (unsupported
    format, over the size cap, no text layer, unreadable).
    Zero silent misses. A converter that returns almost no
    text (<20 characters) is a "no text layer" file, never a
    blank row in the index.
  * Versioned chunks, not silent edits (no-fade for documents):
    when a file changes, its old chunks are superseded, not
    overwritten; when a file is deleted, its chunks are
    superseded too. Superseded chunks never answer a question,
    but they are kept, so the library never pretends an old
    version never existed.
  * The index is derived and rebuildable: source files stay
    plain files in place; lose the index and it rebuilds from
    the folders.

Converters (tiered, best first, every tier optional — a
missing converter degrades plainly, never silently):
  PDF: pypdf first (per-page text, so citations carry a real
    page number), then MarkItDown (structure, no page numbers),
    then the `pdftotext` command, then a small stdlib extractor
    (Flate streams, Tj/TJ operators — best effort, plainly
    labelled). A PDF with no text layer goes to OCR
    (`pdftoppm` + `tesseract`, both present on this machine)
    when both are available; otherwise it is honestly "not
    indexed: no text layer".
  DOCX: MarkItDown, then python-docx, then a stdlib zip/XML
    reader. XLSX / PPTX: MarkItDown, then a stdlib zip/XML
    reader (tables become Markdown tables). HTML / EPUB:
    MarkItDown, then a stdlib tag stripper / zip reader.
  TXT / MD / CSV: read directly (stdlib only).
  MarkItDown is an optional one-time install, never bundled —
  install it into Wren's own venv (Windows:
  ``.venv\\Scripts\\python.exe -m pip install
  'markitdown[pdf,docx,xlsx,pptx]'``; Linux:
  ``.venv/bin/python -m pip install
  'markitdown[pdf,docx,xlsx,pptx]'``) (~80 MB).
  pypdf is an optional one-time install, same venv command
  with ``pypdf``.
  Neither is required: with neither installed the library
  still indexes TXT/MD/CSV and DOCX/XLSX/PPTX via the stdlib
  readers, and says plainly which files it could not read.

Chunking (research note #12 §2): structure-aware, headings
first, 400-512 tokens with 10-20% overlap. In characters
(~4 per token): target 1800 chars, overlap 270 chars (15%).
Tables stay whole — a Markdown table block is never split,
even if it alone runs over the target. Every chunk carries a
deterministic contextual prefix (file name + section + page),
embedded and FTS-indexed with the chunk, the same Layer 1
idea as tools/memory_prefix.py.

Retrieval (the memory constants, reused, not reinvented):
BM25 (FTS5) top-20 + vector top-20, fused with RRF(k=60),
then MMR(lambda=0.75). The vector leg is brute-force cosine
over the vectors stored on the chunk rows (fine at library
scale: a few thousand chunks). Embeddings come from the
MiniLM embedder the memory already uses
(tools/vector_search.py); without it, search is keyword-only
and says so.

Abstention is decided in code, in ask(): the best chunk must
clear the gate (a real keyword overlap or a vector cosine at
or above the tuned floor, and a fused rank at or above the
floor). Below it, the answer is exactly "I don't have that
in your documents." plus which folders were searched. The
citation check then verifies every claim in code: the cited
chunk must exist as a live chunk in the index, and the quoted
words must actually appear in it. A claim that fails either
check is dropped with its citation; an answer with no
surviving claim abstains.

Disagreement: when the top chunks from two different files
give different values for the same thing (different $ amounts
or different dates in sentences about the queried item), the
answer reports both, cited, and does not average them or
silently pick one.

Stdlib only in this file, plus the optional converters above.
No network beyond 127.0.0.1 (the embedder server, when used).
Never raises on scan/search/ask: a failure is a report, not
a crash — one bad file never breaks the library.

Stage 2 S6 — Scan-and-file: the filing half lives at the end
of this file (tag_document, preview_scan, confirm_filing,
file_paper). Tagging is deterministic rules, never a guess;
the filed copy is a searchable PDF (stdlib-written text
layer) plus a plain-text copy, with the original kept
alongside, byte-verified; amounts, dates, and account numbers
are shown back with their S5 OCR confidence and nothing is
filed until the owner says yes. Camera and flatbed capture
are NOT built — capture_sources() says so plainly. No new
switch: scan-and-file rides ask_my_files, default OFF.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unicodedata
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

from tools import venv_pip

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
PROJECTS_DIR = BASE / "projects"
DEFAULT_DB_PATH = SELF_DIR / "library.db"
DEFAULT_CONFIG_PATH = SELF_DIR / "library.json"

SCHEMA_VERSION = 1

# -- chunking constants (note #12 §2: 400-512 tokens, 10-20%
# overlap; ~4 chars per token) --------------------------------
CHUNK_TARGET_CHARS = 1800
CHUNK_OVERLAP_CHARS = 270
MIN_TEXT_CHARS = 20
# A file bigger than this is not ingested in a chat-time scan;
# it is reported, not silently skipped (Stage 3 queues big
# files as background work — not built here).
MAX_FILE_BYTES = 20 * 1024 * 1024

# -- retrieval constants (the memory constants, reused) --------
RRF_K = 60
MMR_LAMBDA = 0.75
FTS_TOP_N = 20
VECTOR_TOP_N = 20
DEFAULT_TOP_K = 5

# -- abstention gate (tuned on the golden set, see
# tests/test_document_library.py + runs/library-golden-*.md):
# a chunk clears the gate when it is ranked near the top of at
# least one leg (RRF at or above the floor) AND it shares a
# content word with the question or its meaning is close
# (cosine at or above the floor). Either leg alone is not
# enough: a keyword hit with no meaning and a meaning hit with
# no shared word are both how a wrong chunk sneaks in.
ABSTAIN_RRF_FLOOR = 1.0 / (RRF_K + 9)  # ~rank 10 in one leg
ABSTAIN_COSINE_FLOOR = 0.30

SUPPORTED_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".pdf", ".docx",
    ".xlsx", ".pptx", ".html", ".htm", ".epub",
}

_STOPWORDS = frozenset(
    "a an the and or of to in on for is are was were what when "
    "where which who whom how why did does do is it its this "
    "that with from by at as be been have has had i you he she "
    "we they my your his her our their me him us them there "
    "here not no yes if then than so such about into over under "
    "please tell show find get give know".split())

_MONEY_RE = re.compile(r"\$[\d,]+(?:\.\d{2})?")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]+\"?|'?\s*|[^.!?]+$")


# ---------------------------------------------------------------------------
# System no-touch zone
# ---------------------------------------------------------------------------

def _system_roots(is_windows=None):
    """Absolute paths that are never library folders and never
    walked, per OS. Wren detects its OS at runtime and uses
    that machine's rules (design pass §4, Know-its-OS rule).
    ``is_windows`` is injectable for tests (defaults to
    os.name == "nt"); do not monkeypatch os.name instead —
    pathlib dispatches on it and breaks."""
    if is_windows is None:
        is_windows = os.name == "nt"
    if is_windows:
        roots = []
        for var in ("SystemRoot", "ProgramFiles",
                    "ProgramFiles(x86)", "ProgramData"):
            val = os.environ.get(var)
            if val:
                roots.append(Path(val))
        # No drive letters here: listing C:\ or D:\ as a system
        # root makes EVERY path on that drive a "system path"
        # (is_system_path checks whether a root is in the path's
        # parents), so the library refused every folder on C: or
        # D: — including the default ~/Documents — and was dead
        # on Windows. A bare drive root is already refused by
        # the len(p.parts) <= 1 check in is_system_path below.
        return roots
    return [Path(p) for p in (
        "/bin", "/boot", "/dev", "/etc", "/lib", "/lib64",
        "/proc", "/sbin", "/snap", "/sys", "/usr", "/var")]


def is_system_path(path):
    """True when the path is, or is inside, a system root, or is
    a bare drive / filesystem root. Never raises."""
    try:
        p = Path(path).expanduser().resolve()
    except Exception:
        return True
    for root in _system_roots():
        try:
            r = root.resolve()
        except Exception:
            r = root
        if p == r or r in p.parents:
            return True
    if len(p.parts) <= 1:
        return True
    return False


def safe_library_folder(folder):
    """True when a folder may be a library folder: it exists (or
    is a configured-but-missing default, which scan() reports
    plainly), it is not a system path, it is not the user's home
    itself, it is not a drive root, and it is not inside the
    app's own tree except for the projects folder (the app's
    models/, self/, bin/ hold model files and app state, not
    documents). Returns (ok, reason)."""
    try:
        p = Path(folder).expanduser()
        resolved = p.resolve()
    except Exception as e:
        return False, "I could not read that folder (%s)." % e
    if is_system_path(resolved):
        return False, ("%s is a system folder — Wren never "
                       "indexes system files." % folder)
    try:
        home = Path.home().resolve()
        if resolved == home:
            return False, ("Your whole home folder is not a "
                           "library folder — pick a folder inside "
                           "it, like Documents.")
    except Exception:
        pass
    try:
        base = BASE.resolve()
        if resolved != PROJECTS_DIR.resolve() and (
                resolved == base or base in resolved.parents):
            return False, ("%s is inside Wren's own app folder — "
                           "only the projects folder is a library "
                           "folder." % folder)
    except Exception:
        pass
    return True, ""


def _file_is_safe(path, folder_roots):
    """True when a file found on a walk may be indexed: inside
    one of the library folders (after resolving symlinks), not
    hidden, not inside a hidden directory, not a system path.
    Symlinks that escape the library folder are refused."""
    try:
        p = Path(path)
        resolved = p.resolve()
    except Exception:
        return False
    if is_system_path(resolved):
        return False
    if resolved.name.startswith("."):
        return False
    if any(part.startswith(".") for part in resolved.parts):
        return False
    for root in folder_roots:
        try:
            if resolved == root or root in resolved.parents:
                return True
        except Exception:
            continue
    return False


# ---------------------------------------------------------------------------
# Config — self/library.json
# ---------------------------------------------------------------------------

def default_folders():
    """Decision 50: Documents + Wren's projects folder. The
    owner can add or remove folders; these are the defaults."""
    return [str(Path.home() / "Documents"), str(PROJECTS_DIR)]


def load_config(path=None):
    """The library config dict. Missing or unreadable file ->
    the defaults (never a crash, never an empty library by
    accident)."""
    path = Path(path) if path else DEFAULT_CONFIG_PATH
    config = {"folders": default_folders(),
              "max_file_bytes": MAX_FILE_BYTES,
              "scan_folder": str(Path.home() / "Documents"
                                 / "Scans"),
              "filed_folder": str(Path.home() / "Documents"
                                  / "Filed")}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return config
    if not isinstance(data, dict):
        return config
    folders = data.get("folders")
    if isinstance(folders, list):
        kept = [str(f) for f in folders if isinstance(f, str)
                and f.strip()]
        if kept:
            config["folders"] = kept
    try:
        cap = int(data.get("max_file_bytes") or MAX_FILE_BYTES)
        if cap > 0:
            config["max_file_bytes"] = cap
    except (TypeError, ValueError):
        pass
    for key in ("scan_folder", "filed_folder"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            config[key] = value
    return config


def save_config(config, path=None):
    """Atomic save of the config. Returns True when it landed."""
    path = Path(path) if path else DEFAULT_CONFIG_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(config, indent=2),
                       encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def add_folder(folder, path=None):
    """Add a library folder. Returns (ok, message). A system /
    home / app folder is refused plainly, never added."""
    ok, reason = safe_library_folder(folder)
    if not ok:
        return False, reason
    config = load_config(path)
    folders = list(config["folders"])
    norm = str(Path(folder).expanduser())
    if norm in folders:
        return True, "%s is already a library folder." % norm
    folders.append(norm)
    config["folders"] = folders
    if save_config(config, path):
        return True, "%s is now a library folder. Run a scan to index it." % norm
    return False, "I could not save the library settings."


def remove_folder(folder, path=None):
    """Remove a library folder from the config. The files stay
    where they are; their chunks are superseded on the next
    scan, so they stop answering questions. Returns
    (ok, message)."""
    config = load_config(path)
    folders = list(config["folders"])
    norm = str(Path(folder).expanduser())
    if norm not in folders:
        return False, "%s is not a library folder." % norm
    folders.remove(norm)
    config["folders"] = folders
    if save_config(config, path):
        return True, ("%s is no longer a library folder. Its "
                      "files stay where they are; run a scan so "
                      "their passages stop answering questions."
                      % norm)
    return False, "I could not save the library settings."


def ask_my_files_enabled(switches_path=None):
    """True only when the ask_my_files switch is on. A missing
    or unreadable switches file reads as off — the library
    never runs on a guess."""
    path = Path(switches_path) if switches_path else \
        SELF_DIR / "switches.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    return bool(data.get("ask_my_files", False))


# ---------------------------------------------------------------------------
# Converters — file -> (markdown text, page spans, converter, status)
# ---------------------------------------------------------------------------

def _file_date(path):
    """The file's modified date, YYYY-MM-DD — the date a
    citation shows. It is the file's date, labelled as such;
    a file carries no better date of its own."""
    try:
        ts = Path(path).stat().st_mtime
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
            "%Y-%m-%d")
    except OSError:
        return ""


def _sha256_file(path):
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return ""


def _strip_html(text):
    """Plain-text extraction from HTML, stdlib only."""

    class _Stripper(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []

        def handle_data(self, data):
            if data.strip():
                self.parts.append(data.strip())

        def handle_starttag(self, tag, attrs):
            if tag in ("p", "div", "h1", "h2", "h3", "h4", "li",
                       "tr", "br"):
                self.parts.append("\n")

    stripper = _Stripper()
    try:
        stripper.feed(text or "")
    except Exception:
        return text or ""
    return "\n".join(p for p in stripper.parts if p).strip()


def _zip_xml_text(path, xml_names):
    """Text runs out of an Office/OpenDocument zip: every
    <a:t> / <w:t> run, grouped per part. Returns
    {part_name: text} or None when the zip cannot be read."""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return None
    out = {}
    try:
        for name in zf.namelist():
            if not any(name.endswith(suf) for suf in xml_names):
                continue
            try:
                raw = zf.read(name)
            except (KeyError, OSError):
                continue
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                continue
            runs = []
            for elem in root.iter():
                tag = elem.tag.rsplit("}", 1)[-1]
                if tag in ("t",):
                    runs.append(elem.text or "")
                elif tag in ("p", "tr"):
                    runs.append("\n")
            out[name] = "".join(runs).strip()
    finally:
        try:
            zf.close()
        except Exception:
            pass
    return out


def _docx_stdlib(path):
    """DOCX via the stdlib zip/XML reader: paragraphs and table
    cells, in document order, as Markdown-ish text."""
    parts = _zip_xml_text(path, (".xml",))
    if parts is None:
        return None
    doc = parts.get("word/document.xml", "")
    if not doc:
        return None
    # Rebuild paragraphs properly: split on the paragraph marks
    # the zip reader left as newlines, drop empties.
    lines = [ln.strip() for ln in doc.split("\n")]
    text = "\n\n".join(ln for ln in lines if ln)
    return text or None


def _xlsx_stdlib(path):
    """XLSX via the stdlib zip/XML reader: each sheet becomes
    a Markdown table. Shared strings resolved."""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return None
    shared = []
    try:
        try:
            raw = zf.read("xl/sharedStrings.xml")
            root = ET.fromstring(raw)
            for si in root:
                shared.append("".join(
                    (t.text or "") for t in si.iter()
                    if t.tag.rsplit("}", 1)[-1] == "t"))
        except (KeyError, ET.ParseError):
            pass
        sheets = []
        for name in zf.namelist():
            if not (name.startswith("xl/worksheets/sheet")
                    and name.endswith(".xml")):
                continue
            try:
                root = ET.fromstring(zf.read(name))
            except (KeyError, ET.ParseError):
                continue
            rows = []
            for row in root.iter():
                if row.tag.rsplit("}", 1)[-1] != "row":
                    continue
                cells = []
                for cell in row:
                    if cell.tag.rsplit("}", 1)[-1] != "c":
                        continue
                    ctype = cell.get("t")
                    value = ""
                    for child in cell:
                        tag = child.tag.rsplit("}", 1)[-1]
                        if tag == "v":
                            value = child.text or ""
                        elif tag == "is":
                            value = "".join(
                                (t.text or "") for t in child.iter()
                                if t.tag.rsplit("}", 1)[-1] == "t")
                    if ctype == "s":
                        try:
                            value = shared[int(value)]
                        except (ValueError, IndexError):
                            value = ""
                    cells.append(value)
                if any(cells):
                    rows.append(cells)
            if rows:
                sheets.append(rows)
    finally:
        try:
            zf.close()
        except Exception:
            pass
    if not sheets:
        return None
    blocks = []
    for i, rows in enumerate(sheets):
        blocks.append("## Sheet %d" % (i + 1))
        width = max(len(r) for r in rows)
        for r in rows:
            cells = list(r) + [""] * (width - len(r))
            blocks.append("| " + " | ".join(cells) + " |")
    return "\n".join(blocks) or None


def _pptx_stdlib(path):
    """PPTX via the stdlib zip/XML reader: one section per
    slide, in slide order."""
    parts = _zip_xml_text(path, (".xml",))
    if parts is None:
        return None
    slides = sorted(
        (name, text) for name, text in parts.items()
        if "/slides/slide" in name and text)
    if not slides:
        return None
    blocks = []
    for i, (_name, text) in enumerate(slides):
        blocks.append("## Slide %d\n\n%s" % (i + 1, text))
    return "\n\n".join(blocks) or None


def _epub_stdlib(path):
    """EPUB via the stdlib zip reader: every XHTML chapter,
    tags stripped, in archive order."""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return None
    chapters = []
    try:
        for name in zf.namelist():
            if not name.lower().endswith((".xhtml", ".html",
                                           ".htm")):
                continue
            try:
                raw = zf.read(name).decode("utf-8", errors="replace")
            except (KeyError, OSError):
                continue
            chapters.append(_strip_html(raw))
    finally:
        try:
            zf.close()
        except Exception:
            pass
    text = "\n\n".join(c for c in chapters if c.strip())
    return text or None


def _pdf_stdlib(path):
    """Minimal PDF text extraction, stdlib only: FlateDecode
    streams, Tj / TJ operators. Best effort — it reads simple
    born-digital PDFs and says nothing about the rest. Page
    numbers come from the /Type /Page objects in order."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None, []
    pages = []
    # Page objects in file order are a usable page order for
    # simple PDFs; a full xref walk is Stage 2 work.
    page_markers = [m.start() for m in
                    re.finditer(rb"/Type\s*/Page[^s]", raw)]
    streams = re.findall(
        rb"stream\r?\n(.*?)endstream", raw, flags=re.S)
    texts = []
    for stream in streams:
        data = stream.strip(b"\r\n")
        try:
            import zlib

            try:
                data = zlib.decompress(data)
            except zlib.error:
                pass
        except Exception:
            pass
        chunks = []
        for m in re.finditer(
                rb"\((?:[^()\\]|\\.)*\)\s*Tj", data):
            try:
                s = m.group(0)
                inner = s[1:s.rindex(b")")]
                chunks.append(inner.decode("utf-8", errors="replace"))
            except Exception:
                continue
        for m in re.finditer(rb"\[(.*?)\]\s*TJ", data, flags=re.S):
            parts = re.findall(rb"\((?:[^()\\]|\\.)*\)", m.group(1))
            word = "".join(
                p[1:-1].decode("utf-8", errors="replace")
                for p in parts)
            chunks.append(word)
        if chunks:
            texts.append(" ".join(chunks))
    if not texts:
        return None, []
    # Attribute one text block per page, in order; extra blocks
    # join the last page rather than inventing pages.
    n_pages = max(1, len(page_markers))
    spans = []
    joined = []
    pos = 0
    for i, text in enumerate(texts):
        page_no = min(i + 1, n_pages)
        joined.append(text)
        spans.append((page_no, pos, pos + len(text)))
        pos += len(text) + 1
    return "\n".join(joined), spans


def _pdf_via_pdftotext(path):
    """`pdftotext -layout` when the command exists: exact page
    breaks (form feeds) and good plain text."""
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None, []
    if proc.returncode != 0:
        return None, []
    text = proc.stdout.decode("utf-8", errors="replace")
    if not text.strip():
        return None, []
    spans = []
    pos = 0
    for i, page in enumerate(text.split("\x0c")):
        spans.append((i + 1, pos, pos + len(page)))
        pos += len(page) + 1
    return text.replace("\x0c", "\n"), spans


def _pdf_via_pypdf(path):
    """pypdf, when installed: per-page text with real page
    numbers. The first PDF path — page-accurate citations are
    a stated requirement, and pypdf is a small pure-Python
    install (into Wren's own venv — see venv_pip). V36,
    Nov 18: installed on first use and verified by import,
    like the other libraries — a PDF question is an action,
    so the install belongs here, not on a status probe."""
    try:
        from pypdf import PdfReader
    except ImportError:
        ok, _detail = venv_pip.ensure_packages(
            sys.executable, ["pypdf"], timeout=180)
        if not ok:
            return None, []
        try:
            from pypdf import PdfReader
        except ImportError:
            return None, []
    try:
        reader = PdfReader(str(path))
        pages = []
        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                pages.append("")
    except Exception:
        return None, []
    text = "\n".join(pages)
    if not text.strip():
        return None, []
    spans = []
    pos = 0
    for i, page in enumerate(pages):
        spans.append((i + 1, pos, pos + len(page)))
        pos += len(page) + 1
    return text, spans


def _pdf_ocr(path, workdir):
    """OCR backstop for image-only PDFs: pdftoppm renders each
    page to PNG, tesseract reads it. Only when both commands
    exist; returns (text, spans) or (None, []). Slow on big
    files — callers cap it by file size first."""
    import shutil

    if not shutil.which("pdftoppm") or not shutil.which("tesseract"):
        return None, []
    tmp = Path(tempfile.mkdtemp(prefix="wren-library-ocr-",
                                dir=str(workdir)))
    try:
        proc = subprocess.run(
            ["pdftoppm", "-png", "-r", "200", str(path),
             str(tmp / "page")],
            capture_output=True, timeout=300)
        if proc.returncode != 0:
            return None, []
        pages = []
        for img in sorted(tmp.glob("page-*.png")):
            out = tmp / (img.stem + ".txt")
            try:
                r = subprocess.run(
                    ["tesseract", str(img), str(out.with_suffix("")),
                     "--psm", "6"],
                    capture_output=True, timeout=120)
                if r.returncode == 0 and out.exists():
                    pages.append(out.read_text(
                        encoding="utf-8", errors="replace"))
                else:
                    pages.append("")
            except (OSError, subprocess.SubprocessError):
                pages.append("")
        text = "\n".join(pages)
        if len(text.strip()) < MIN_TEXT_CHARS:
            return None, []
        spans = []
        pos = 0
        for i, page in enumerate(pages):
            spans.append((i + 1, pos, pos + len(page)))
            pos += len(page) + 1
        return text, spans
    except (OSError, subprocess.SubprocessError):
        return None, []
    finally:
        try:
            import shutil as _sh

            _sh.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass


def _via_markitdown(path):
    """MarkItDown, when installed: one call, keeps headings,
    lists, and tables as Markdown. No page numbers — callers
    that need pages use another converter first. V36, Nov 18:
    installed on first use and verified by import, like the
    other libraries — a document question is an action, so the
    install belongs here. A failed install falls back to the
    stdlib readers (None), never a crash."""
    try:
        from markitdown import MarkItDown
    except ImportError:
        ok, _detail = venv_pip.ensure_packages(
            sys.executable, ["markitdown[pdf,docx,xlsx,pptx]"],
            imports=["markitdown"],
            pip_map={"markitdown": "markitdown[pdf,docx,xlsx,pptx]"},
            timeout=300)
        if not ok:
            return None
        try:
            from markitdown import MarkItDown
        except ImportError:
            return None
    try:
        result = MarkItDown().convert(str(path))
        text = (result.text_content or "").strip()
        return text or None
    except Exception:
        return None


def _via_python_docx(path):
    try:
        import docx
    except ImportError:
        return None
    try:
        doc = docx.Document(str(path))
    except Exception:
        return None
    parts = []
    for para in doc.paragraphs:
        if para.text.strip():
            parts.append(para.text)
    for table in doc.tables:
        rows = []
        for row in table.rows:
            rows.append("| " + " | ".join(
                c.text.strip() for c in row.cells) + " |")
        if rows:
            parts.append("\n".join(rows))
    text = "\n\n".join(parts)
    return text or None


def extract_text(path, workdir=None, max_bytes=MAX_FILE_BYTES):
    """One file -> (text, page_spans, converter, status, reason).

    text is Markdown-ish text, or "" when nothing could be
    read. page_spans is [(page_no, char_start, char_end)] when
    the converter knows pages, else []. status is "indexed" or
    "not-indexed"; reason is the plain-language why. Never
    raises — an unreadable file is a status, not a crash."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTS:
        return "", [], "", "not-indexed", (
            "not indexed: unsupported format (%s)" % (suffix or "no extension"))
    try:
        size = path.stat().st_size
    except OSError as e:
        return "", [], "", "not-indexed", (
            "not indexed: could not be read (%s)" % e)
    if size == 0:
        return "", [], "", "not-indexed", "not indexed: empty file"
    if size > max_bytes:
        return "", [], "", "not-indexed", (
            "not indexed: over the size cap (%d MB)"
            % (max_bytes // (1024 * 1024)))

    # Plain text first: no converter needed, no surprises.
    if suffix in (".txt", ".md", ".markdown", ".csv"):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return "", [], "", "not-indexed", (
                "not indexed: could not be read (%s)" % e)
        if len(text.strip()) < MIN_TEXT_CHARS:
            return "", [], "", "not-indexed", (
                "not indexed: no text layer (under %d characters "
                "of text)" % MIN_TEXT_CHARS)
        return text, [], "plain-text", "indexed", ""

    if suffix == ".pdf":
        text, spans = _pdf_via_pypdf(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, spans, "pypdf", "indexed", ""
        text = _via_markitdown(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "markitdown", "indexed", ""
        text, spans = _pdf_via_pdftotext(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, spans, "pdftotext", "indexed", ""
        text, spans = _pdf_stdlib(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, spans, "stdlib-pdf", "indexed", ""
        # No text layer: OCR backstop, then an honest status.
        workdir = Path(workdir) if workdir else BASE / "self"
        text, spans = _pdf_ocr(path, workdir)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, spans, "tesseract-ocr", "indexed", ""
        return "", [], "", "not-indexed", (
            "not indexed: no text layer (a scanned or image-only "
            "PDF — OCR needs pdftoppm + tesseract, or Docling "
            "in Stage 2)")

    if suffix == ".docx":
        text = _via_markitdown(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "markitdown", "indexed", ""
        text = _via_python_docx(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "python-docx", "indexed", ""
        text = _docx_stdlib(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "stdlib-docx", "indexed", ""
        return "", [], "", "not-indexed", (
            "not indexed: no text layer (could not read this "
            "Word file with any available converter)")

    if suffix == ".xlsx":
        text = _via_markitdown(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "markitdown", "indexed", ""
        text = _xlsx_stdlib(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "stdlib-xlsx", "indexed", ""
        return "", [], "", "not-indexed", (
            "not indexed: no text layer (could not read this "
            "spreadsheet with any available converter)")

    if suffix == ".pptx":
        text = _via_markitdown(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "markitdown", "indexed", ""
        text = _pptx_stdlib(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "stdlib-pptx", "indexed", ""
        return "", [], "", "not-indexed", (
            "not indexed: no text layer (could not read these "
            "slides with any available converter)")

    if suffix in (".html", ".htm"):
        text = _via_markitdown(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "markitdown", "indexed", ""
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return "", [], "", "not-indexed", (
                "not indexed: could not be read (%s)" % e)
        text = _strip_html(raw)
        if len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "stdlib-html", "indexed", ""
        return "", [], "", "not-indexed", (
            "not indexed: no text layer (no readable text in "
            "this page)")

    if suffix == ".epub":
        text = _via_markitdown(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "markitdown", "indexed", ""
        text = _epub_stdlib(path)
        if text and len(text.strip()) >= MIN_TEXT_CHARS:
            return text, [], "stdlib-epub", "indexed", ""
        return "", [], "", "not-indexed", (
            "not indexed: no text layer (could not read this "
            "book with any available converter)")

    return "", [], "", "not-indexed", (
        "not indexed: unsupported format (%s)" % suffix)


# ---------------------------------------------------------------------------
# Chunking — structure-aware, tables stay whole
# ---------------------------------------------------------------------------

def render_chunk_prefix(file_name, section, page):
    """The deterministic contextual prefix for one chunk
    (Layer 1, like tools/memory_prefix.py): file name +
    section + page. The same chunk always renders the same
    prefix — no model is ever called here."""
    parts = ["From %s" % file_name]
    if section:
        parts.append("section: %s" % section)
    if page:
        parts.append("page %s" % page)
    return ", ".join(parts) + "."


def _split_blocks(text):
    """Markdown text -> blocks: ("heading", level, text),
    ("table", text), ("para", text). A table block is every
    consecutive line starting with '|' — it is one block and
    is never split later."""
    blocks = []
    lines = (text or "").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            blocks.append(("heading", len(heading.group(1)),
                           heading.group(2).strip()))
            i += 1
            continue
        if stripped.startswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i].rstrip())
                i += 1
            blocks.append(("table", 0, "\n".join(table_lines)))
            continue
        if not stripped:
            i += 1
            continue
        para_lines = []
        while i < len(lines):
            s = lines[i].strip()
            if not s:
                break
            if re.match(r"^#{1,6}\s+", s) or s.startswith("|"):
                break
            para_lines.append(lines[i].rstrip())
            i += 1
        blocks.append(("para", 0, "\n".join(para_lines)))
    return blocks


def _page_for_span(start, end, page_spans):
    """The page holding most of [start, end), or None when the
    converter did not know pages."""
    if not page_spans:
        return None
    best, best_overlap = None, 0
    for page_no, p_start, p_end in page_spans:
        overlap = max(0, min(end, p_end) - max(start, p_start))
        if overlap > best_overlap:
            best, best_overlap = page_no, overlap
    return best


def _split_long_para(text, max_len):
    """A paragraph longer than a chunk, cut by size inside
    the section: sentences first, then words when one
    sentence alone is still too long. Headings and tables
    never come through here — only plain paragraphs do."""
    sentences = [s.strip() for s in _SENTENCE_RE.findall(text or "")
                 if s.strip()]
    if not sentences:
        sentences = [text]
    pieces = []
    current = ""
    for sent in sentences:
        while len(sent) > max_len:
            # One giant sentence: hard-cut on words.
            words = sent.split(" ")
            part, rest = [], []
            size = 0
            for word in words:
                if size + len(word) + 1 > max_len and part:
                    rest.append(word)
                else:
                    part.append(word)
                    size += len(word) + 1
            pieces.append(" ".join(part))
            sent = " ".join(rest)
            if not sent:
                break
        if current and len(current) + len(sent) + 1 > max_len:
            pieces.append(current)
            current = sent
        elif current:
            current = current + " " + sent
        else:
            current = sent
    if current:
        pieces.append(current)
    return [p for p in pieces if p]


def chunk_markdown(text, file_name, page_spans=None):
    """Structure-aware chunks of Markdown text. Returns a list
    of {"text", "prefix", "section", "page", "start", "end"}.

    Headings set the section path; only a section that is too
    long is cut by size. A table block is never split. Chunks
    run 400-512 tokens (~1600-2048 chars) with 15% overlap —
    the overlap tail is the end of the previous chunk, so a
    fact on a boundary still appears whole in some chunk."""
    page_spans = page_spans or []
    blocks = _split_blocks(text or "")
    chunks = []
    section_stack = []  # (level, title)
    current = []  # (block_text, start, end)
    current_len = 0
    pos = 0  # char offset in the source text, approximate

    def section_path():
        return " > ".join(t for _lvl, t in section_stack) or ""

    def close_chunk():
        nonlocal current, current_len
        if not current:
            return
        chunk_text = "\n\n".join(b for b, _s, _e in current)
        start = current[0][1]
        end = current[-1][2]
        page = _page_for_span(start, end, page_spans)
        chunks.append({
            "text": chunk_text,
            "prefix": render_chunk_prefix(
                file_name, section_path(), page),
            "section": section_path(),
            "page": page,
            "start": start,
            "end": end,
        })
        # Overlap: the tail of this chunk seeds the next one.
        tail = chunk_text[-CHUNK_OVERLAP_CHARS:]
        cut = tail.find(" ")
        if cut > 0:
            tail = tail[cut + 1:]
        current = [(tail, end - len(tail), end)] if tail else []
        current_len = len(tail)

    def _add_block(kind, block_text):
        nonlocal current, current_len, pos
        block_len = len(block_text)
        # A table stays whole even over the target: close
        # first, then its own chunk.
        if kind == "table" and current_len > 0 and \
                current_len + block_len > CHUNK_TARGET_CHARS:
            close_chunk()
        if current_len > 0 and \
                current_len + block_len > CHUNK_TARGET_CHARS:
            close_chunk()
        current.append((block_text, pos, pos + block_len))
        current_len += block_len + 2
        pos += block_len + 2

    for kind, level, block_text in blocks:
        if kind == "heading":
            while section_stack and section_stack[-1][0] >= level:
                section_stack.pop()
            section_stack.append((level, block_text))
            # A heading starts a fresh chunk when the current
            # one already holds real content — headings are
            # boundaries, not filler.
            if current_len > 200:
                close_chunk()
            continue
        # A paragraph longer than a chunk is cut by size inside
        # its section; a table is never cut (it stays whole
        # even over the target).
        sub_blocks = [block_text]
        if kind == "para" and len(block_text) > CHUNK_TARGET_CHARS:
            sub_blocks = _split_long_para(block_text,
                                          CHUNK_TARGET_CHARS)
        for sub in sub_blocks:
            _add_block(kind, sub)
    close_chunk()
    # Drop the pure-overlap tail chunk (a chunk that is only
    # the overlap seed of a closed chunk carries no new text).
    if len(chunks) > 1:
        last = chunks[-1]
        if len(last["text"]) <= CHUNK_OVERLAP_CHARS and \
                last["text"].strip() and \
                chunks[-2]["text"].endswith(last["text"].strip()):
            chunks.pop()
    return chunks


# ---------------------------------------------------------------------------
# The index — SQLite + FTS5 + a vector column on the chunk row
# ---------------------------------------------------------------------------

def _pack_floats(vec):
    return struct.pack("<%df" % len(vec), *[float(x) for x in vec])


def _unpack_floats(blob):
    if blob is None:
        return None
    try:
        blob = bytes(blob)
    except Exception:
        return None
    if not blob or len(blob) % 4:
        return None
    return list(struct.unpack("<%df" % (len(blob) // 4), blob))


def _chunk_text_hash(prefix, text):
    """The hash a stored chunk vector is tied to: the exact
    text it was embedded from (prefix + " " + text). Same
    rule as tools/memory_sqlite.py — a vector is trusted only
    while this still matches."""
    raw = " ".join(((prefix or "") + " " + (text or "")).split())
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def connect(db_path):
    """A connection to a library database (created when
    missing). Autocommit: writers issue their own explicit
    BEGIN / COMMIT, like tools/memory_sqlite.py."""
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    conn.execute("PRAGMA journal_mode=DELETE")
    return conn


def _create_schema(conn):
    """Create the tables. Returns True when FTS5 is live."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS meta ("
        " key TEXT PRIMARY KEY, value TEXT)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS files ("
        " id INTEGER PRIMARY KEY, path TEXT UNIQUE, name TEXT,"
        " sha256 TEXT, size INTEGER, mtime REAL,"
        " status TEXT, reason TEXT, converter TEXT,"
        " file_date TEXT, indexed_at TEXT)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chunks ("
        " id INTEGER PRIMARY KEY, file_id INTEGER,"
        " chunk_index INTEGER, text TEXT, prefix TEXT,"
        " section TEXT, page INTEGER, status TEXT,"
        " embedding BLOB, embedding_hash TEXT,"
        " FOREIGN KEY(file_id) REFERENCES files(id))")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunks_file"
        " ON chunks(file_id)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunks_status"
        " ON chunks(status)")
    fts_ok = True
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts"
            " USING fts5(text, prefix, content='chunks',"
            " content_rowid='id', tokenize='unicode61')")
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS chunks_fts_ai AFTER"
            " INSERT ON chunks BEGIN INSERT INTO chunks_fts"
            "(rowid, text, prefix) VALUES (new.id, new.text,"
            " new.prefix); END")
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS chunks_fts_ad AFTER"
            " DELETE ON chunks BEGIN INSERT INTO chunks_fts"
            "(chunks_fts, rowid, text, prefix) VALUES ('delete',"
            " old.id, old.text, old.prefix); END")
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS chunks_fts_au AFTER"
            " UPDATE ON chunks BEGIN INSERT INTO chunks_fts"
            "(chunks_fts, rowid, text, prefix) VALUES ('delete',"
            " old.id, old.text, old.prefix); INSERT INTO"
            " chunks_fts(rowid, text, prefix) VALUES (new.id,"
            " new.text, new.prefix); END")
    except sqlite3.Error:
        fts_ok = False
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES"
                 " ('schema_version', ?)", (str(SCHEMA_VERSION),))
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES"
                 " ('fts5', ?)", ("1" if fts_ok else "0",))
    return fts_ok


def _is_db(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _read_meta(conn):
    try:
        return {k: v for k, v in conn.execute(
            "SELECT key, value FROM meta")}
    except sqlite3.Error:
        return {}


def _supersede_file_chunks(conn, file_id):
    """A file's live chunks become superseded (kept, never
    answering again). No-fade for documents."""
    conn.execute(
        "UPDATE chunks SET status='superseded'"
        " WHERE file_id=? AND status='live'", (file_id,))


def _index_file(conn, path, file_id, max_bytes):
    """Extract + chunk + store one file. Returns (status,
    reason, n_chunks). The caller owns the transaction."""
    text, spans, converter, status, reason = extract_text(
        path, max_bytes=max_bytes)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if status != "indexed":
        conn.execute(
            "UPDATE files SET status=?, reason=?, converter=?,"
            " indexed_at=? WHERE id=?",
            ("not-indexed", reason, converter, now, file_id))
        return status, reason, 0
    chunks = chunk_markdown(text, Path(path).name, spans)
    if not chunks:
        conn.execute(
            "UPDATE files SET status=?, reason=?, converter=?,"
            " indexed_at=? WHERE id=?",
            ("not-indexed",
             "not indexed: no text layer (chunking found no "
             "passages)", converter, now, file_id))
        return "not-indexed", "no passages", 0
    for i, chunk in enumerate(chunks):
        conn.execute(
            "INSERT INTO chunks (file_id, chunk_index, text,"
            " prefix, section, page, status, embedding,"
            " embedding_hash) VALUES (?, ?, ?, ?, ?, ?, 'live',"
            " NULL, NULL)",
            (file_id, i, chunk["text"], chunk["prefix"],
             chunk["section"], chunk["page"]))
    conn.execute(
        "UPDATE files SET status='indexed', reason='',"
        " converter=?, indexed_at=? WHERE id=?",
        (converter, now, file_id))
    # The document graph (Stage 4 S3): extraction at ingest,
    # and only when the knowledge_graph switch is ON — nothing
    # is extracted until she turns the leg on. A graph failure
    # can never break indexing: it is caught and the file
    # stays indexed.
    try:
        from tools import doc_graph as dgmod
        if dgmod.knowledge_graph_enabled():
            dgmod.ingest_document(
                _graph_path_for_ask(), path, chunks)
    except Exception:
        pass
    return "indexed", "", len(chunks)


def _graph_path_for_ask():
    """The document graph's file. A test hook: tests point it
    at a tmp graph so the real tree's graph is never touched."""
    from tools import doc_graph as dgmod
    return dgmod.DEFAULT_GRAPH_PATH


def scan_library(db_path=None, config=None, folders=None):
    """Walk the library folders and bring the index up to
    date: new file -> ingest; changed file (mtime/size, then
    hash) -> supersede old chunks, ingest fresh ones; deleted
    file -> chunks superseded; unchanged file -> skipped.
    Returns a report dict, never raises — one bad file is a
    line in the report, never a broken scan."""
    db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
    config = config or load_config()
    folders = folders if folders is not None else config.get("folders", [])
    max_bytes = int(config.get("max_file_bytes") or MAX_FILE_BYTES)
    report = {"indexed": 0, "updated": 0, "unchanged": 0,
              "files": 0, "chunks": 0, "skipped": [],
              "errors": [], "folders_scanned": [],
              "folders_missing": []}
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = connect(db_path)
    except sqlite3.Error as e:
        report["errors"].append(
            "I could not open the library index %s (%s)."
            % (db_path, e))
        return report
    try:
        _create_schema(conn)
        roots = []
        for folder in folders:
            ok, reason = safe_library_folder(folder)
            if not ok:
                report["errors"].append(reason)
                continue
            p = Path(folder).expanduser()
            if not p.is_dir():
                report["folders_missing"].append(str(folder))
                continue
            roots.append(p.resolve())
            report["folders_scanned"].append(str(folder))
        if not roots:
            return report
        # Known files, by resolved path.
        try:
            known = {row[0]: row[1:] for row in conn.execute(
                "SELECT path, id, sha256, size, mtime, status"
                " FROM files")}
        except sqlite3.Error:
            known = {}
        seen = set()
        for root in roots:
            try:
                entries = sorted(root.rglob("*"))
            except OSError as e:
                report["errors"].append(
                    "I could not walk %s (%s)." % (root, e))
                continue
            for entry in entries:
                try:
                    if not entry.is_file():
                        continue
                except OSError:
                    continue
                if not _file_is_safe(entry, roots):
                    continue
                resolved = str(entry.resolve())
                seen.add(resolved)
                display = str(entry)
                try:
                    stat = entry.stat()
                except OSError as e:
                    report["skipped"].append(
                        {"path": display,
                         "reason": "could not be read (%s)" % e})
                    continue
                old = known.get(resolved)
                if old is not None and old[2] == stat.st_size and \
                        abs(old[3] - stat.st_mtime) < 0.001 and \
                        old[4] in ("indexed", "not-indexed"):
                    report["unchanged"] += 1
                    continue
                # Changed or new: hash to be sure (mtime alone
                # lies — a file can be rewritten in the same
                # second with the same size).
                digest = _sha256_file(entry)
                if old is not None and old[1] == digest and \
                        old[4] in ("indexed", "not-indexed"):
                    report["unchanged"] += 1
                    try:
                        conn.execute(
                            "UPDATE files SET mtime=?, size=?"
                            " WHERE id=?",
                            (stat.st_mtime, stat.st_size, old[0]))
                        conn.commit()
                    except sqlite3.Error:
                        pass
                    continue
                report["files"] += 1
                try:
                    conn.execute("BEGIN")
                    try:
                        if old is None:
                            cur = conn.execute(
                                "INSERT INTO files (path, name,"
                                " sha256, size, mtime, status,"
                                " reason, converter, file_date,"
                                " indexed_at) VALUES (?, ?, ?, ?,"
                                " ?, 'indexing', '', '', ?, '')",
                                (resolved, entry.name, digest,
                                 stat.st_size, stat.st_mtime,
                                 _file_date(entry)))
                            file_id = cur.lastrowid
                            is_new = True
                        else:
                            file_id = old[0]
                            is_new = False
                            _supersede_file_chunks(conn, file_id)
                            conn.execute(
                                "UPDATE files SET sha256=?, size=?,"
                                " mtime=?, file_date=?, status=?"
                                " WHERE id=?",
                                (digest, stat.st_size,
                                 stat.st_mtime, _file_date(entry),
                                 "indexing", file_id))
                        status, reason, n = _index_file(
                            conn, entry, file_id, max_bytes)
                        conn.commit()
                    except Exception:
                        try:
                            conn.rollback()
                        except sqlite3.Error:
                            pass
                        raise
                except Exception as e:
                    report["errors"].append(
                        "I could not index %s (%s)." % (display, e))
                    continue
                if status == "indexed":
                    report["chunks"] += n
                    if is_new:
                        report["indexed"] += 1
                    else:
                        report["updated"] += 1
                else:
                    report["skipped"].append(
                        {"path": display, "reason": reason})
        # Files that vanished: supersede, never delete.
        for path, row in known.items():
            if path in seen:
                continue
            try:
                conn.execute("BEGIN")
                try:
                    _supersede_file_chunks(conn, row[0])
                    conn.execute(
                        "UPDATE files SET status='deleted',"
                        " reason='file no longer in the library"
                        " folder' WHERE id=?", (row[0],))
                    conn.commit()
                except Exception:
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
                    raise
            except Exception as e:
                report["errors"].append(
                    "I could not mark %s as deleted (%s)."
                    % (path, e))
        try:
            conn.execute(
                "INSERT INTO chunks_fts(chunks_fts)"
                " VALUES ('rebuild')")
        except sqlite3.Error:
            pass
    finally:
        conn.close()
    return report


# ---------------------------------------------------------------------------
# Retrieval — FTS5 + vector, RRF k=60 + MMR
# ---------------------------------------------------------------------------

def _tokens(text):
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if len(w) > 1]


def _stem(word):
    """A light stemmer for matching only (never shown): plurals
    and verb endings fold together, so "repairs" matches
    "repair", "needs" matches "need", "quoted" matches
    "quote". Both sides of every comparison are stemmed the
    same way, so a fold can only merge forms of one word —
    it never invents a match between different words."""
    w = word or ""
    if len(w) > 3 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 4 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ed"):
        # len>4 on purpose: "shed" is not "sh" + "ed".
        w = w[:-2]
    elif len(w) > 3 and w.endswith("es"):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s"):
        w = w[:-1]
    if len(w) > 4 and w.endswith("y"):
        # "delivery" and "delivered" fold to "deliver".
        w = w[:-1]
    if len(w) > 3 and w.endswith("e") and not w.endswith("se"):
        # "quote" folds to "quot" (as "quoted" does), but
        # "house" stays "house" — stripping its "e" would make
        # "house" and "houses" the same word, and a question
        # about the house would then match a sentence about
        # hens in houses.
        w = w[:-1]
    return w


def _content_words(text):
    """Content words, stemmed, stopwords dropped. Used for
    every word-overlap decision (claim gate, quote picking,
    disagreement): "quote" and "quoted" are the same word
    here, and "repair" and "repairs" are too."""
    return [_stem(w) for w in _tokens(text)
            if w not in _STOPWORDS]


def _cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _rrf(rankings, k=RRF_K):
    fused = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (k + rank)
    return fused


def _jaccard(a, b):
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _mmr(candidates, fused, embeddings, limit):
    """Greedy MMR (lambda=0.75): relevance first, near-duplicates
    pushed down so five copies of one passage do not crowd out
    the rest. Relevance is NORMALISED (fused / best fused):
    raw RRF scores top out near 0.03, so an unnormalised
    relevance term is always smaller than the similarity
    penalty (up to 0.25) — and MMR then demotes the second-best
    chunk for merely resembling the first. That is exactly the
    disagreement case (two versions of one quote): both must
    survive into the top hits, so relevance and similarity
    have to be on the same 0..1 scale."""
    picked = []
    remaining = sorted(candidates,
                       key=lambda c: -fused.get(c["id"], 0.0))
    max_fused = max((fused.get(c["id"], 0.0) for c in remaining),
                    default=0.0) or 1.0
    while remaining and len(picked) < limit:
        best, best_score = None, None
        for chunk in remaining:
            rel = fused.get(chunk["id"], 0.0) / max_fused
            if not picked:
                sim = 0.0
            else:
                # The penalty applies ONLY within one file: five
                # near-identical passages from the same file must
                # not fill the list. Two DIFFERENT files saying
                # similar things are not duplicates — they are
                # the disagreement case, and both must survive.
                sims = []
                for other in picked:
                    if other.get("file_id") != chunk.get("file_id"):
                        continue
                    if embeddings is not None:
                        sims.append(_cosine(
                            embeddings.get(chunk["id"], []),
                            embeddings.get(other["id"], [])))
                    else:
                        sims.append(_jaccard(
                            _tokens(chunk["text"]),
                            _tokens(other["text"])))
                sim = max(sims) if sims else 0.0
            score = MMR_LAMBDA * rel - (1 - MMR_LAMBDA) * sim
            if best_score is None or score > best_score:
                best, best_score = chunk, score
        picked.append(best)
        remaining.remove(best)
    return picked


def _fts_search(conn, query, top_n=FTS_TOP_N):
    terms = [t for t in _tokens(query) if len(t) > 1]
    if not terms:
        return []
    match = " OR ".join('"%s"' % t for t in terms)
    try:
        meta = _read_meta(conn)
        if meta.get("fts5") != "1":
            return []
        return [r[0] for r in conn.execute(
            "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?"
            " ORDER BY bm25(chunks_fts) LIMIT ?",
            (match, int(top_n)))]
    except sqlite3.Error:
        return []


def _live_chunks(conn):
    """Every live chunk with its file facts, as dicts."""
    rows = conn.execute(
        "SELECT c.id, c.file_id, c.chunk_index, c.text,"
        " c.prefix, c.section, c.page, c.embedding,"
        " c.embedding_hash, f.path, f.name, f.file_date"
        " FROM chunks c JOIN files f ON f.id = c.file_id"
        " WHERE c.status='live' ORDER BY c.id").fetchall()
    out = []
    for r in rows:
        out.append({
            "id": r[0], "file_id": r[1], "chunk_index": r[2],
            "text": r[3], "prefix": r[4], "section": r[5],
            "page": r[6], "_embedding_blob": r[7],
            "_embedding_hash": r[8], "path": r[9],
            "file_name": r[10], "file_date": r[11],
        })
    return out


def search(db_path, query, top_k=DEFAULT_TOP_K, embedder=None,
           max_new_embeddings=100):
    """Search the library: FTS5 top-20 + vector top-20, RRF
    k=60, MMR. Returns a list of chunk dicts (best first),
    each carrying score / rrf / cosine / keyword_overlap, plus
    a "method" note. Never raises — a broken leg is a
    keyword-only search with a plain note, never a crash."""
    db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
    result = {"hits": [], "method": "keyword-only",
              "status": "", "embedded_new": 0}
    if not query or not query.strip():
        result["status"] = "No question was asked."
        return result
    if not db_path.exists() or not _is_db(db_path):
        result["status"] = ("The library index does not exist "
                            "yet — run a scan first.")
        return result
    try:
        conn = connect(db_path)
    except sqlite3.Error as e:
        result["status"] = "I could not open the library index (%s)." % e
        return result
    try:
        chunks = _live_chunks(conn)
        if not chunks:
            result["status"] = ("The library is empty — no files "
                                "have been indexed yet.")
            return result
        by_id = {c["id"]: c for c in chunks}
        fts_ranking = [cid for cid in _fts_search(conn, query)
                       if cid in by_id]
        # Vector leg: stored vectors first; with an embedder,
        # embed the query and any unembedded live chunks (up
        # to the cap), storing them on the row like memory does.
        embeddings = {}
        vector_ranking = []
        query_vec = None
        if embedder is not None:
            try:
                for c in chunks:
                    vec = _unpack_floats(c.pop("_embedding_blob"))
                    if vec is not None and c.pop(
                            "_embedding_hash") == _chunk_text_hash(
                                c["prefix"], c["text"]):
                        embeddings[c["id"]] = vec
                    else:
                        c.pop("_embedding_hash", None)
                for c in chunks:
                    c.pop("_embedding_blob", None)
                query_vec = embedder(query)
                todo = [c for c in chunks
                        if c["id"] not in embeddings]
                todo = todo[:max_new_embeddings]
                if todo:
                    texts = [c["prefix"] + " " + c["text"]
                             for c in todo]
                    if hasattr(embedder, "embed_many"):
                        vecs = embedder.embed_many(texts)
                    else:
                        vecs = [embedder(t) for t in texts]
                    for chunk, vec in zip(todo, vecs):
                        if not vec or len(vec) != len(query_vec):
                            continue
                        embeddings[chunk["id"]] = list(vec)
                        result["embedded_new"] += 1
                        try:
                            conn.execute(
                                "UPDATE chunks SET embedding=?,"
                                " embedding_hash=? WHERE id=?",
                                (_pack_floats(vec),
                                 _chunk_text_hash(chunk["prefix"],
                                                  chunk["text"]),
                                 chunk["id"]))
                            conn.commit()
                        except sqlite3.Error:
                            pass
                scored = sorted(
                    ((cid, _cosine(query_vec, vec))
                     for cid, vec in embeddings.items()),
                    key=lambda kv: -kv[1])
                vector_ranking = [cid for cid, s in scored
                                  if s > 0][:VECTOR_TOP_N]
                result["method"] = "smart"
            except Exception as e:
                result["status"] = (
                    "The embedder could not run (%s) — searched "
                    "by keywords only instead, nothing was lost."
                    % e)
                embeddings = {}
                vector_ranking = []
        else:
            for c in chunks:
                c.pop("_embedding_blob", None)
                c.pop("_embedding_hash", None)
        fused = _rrf([r for r in (fts_ranking, vector_ranking)
                      if r])
        if not fused:
            result["status"] = ("Nothing in the library matched "
                                "those words.")
            return result
        query_words = set(_content_words(query))
        ranked = _mmr([by_id[cid] for cid in fused], fused,
                      embeddings or None, limit=max(top_k * 2, top_k))
        max_rrf = max(fused.values()) or 1.0
        hits = []
        for chunk in ranked[:top_k]:
            chunk = dict(chunk)
            chunk["rrf"] = fused.get(chunk["id"], 0.0)
            chunk["rrf_norm"] = chunk["rrf"] / max_rrf
            chunk["cosine"] = _cosine(
                query_vec, embeddings.get(chunk["id"], [])) \
                if query_vec is not None else 0.0
            chunk["keyword_overlap"] = len(
                query_words & set(_content_words(chunk["text"])))
            hits.append(chunk)
        result["hits"] = hits
        if result["method"] == "smart":
            result["status"] = (
                "Searched by words and by meaning.")
        else:
            result["status"] = (
                "Searched by keywords only — no embedder was "
                "loaded, so meaning was matched by words, not "
                "by what they mean.")
        return result
    finally:
        conn.close()


def embed_unembedded_chunks(db_path, embedder, batch_cap=500):
    """Batch-embed every live chunk with no valid stored
    vector, up to batch_cap. Returns counts; never raises for
    a broken embedder — the failure is reported in the dict
    and the index is untouched."""
    db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
    out = {"embedded": 0, "already_embedded": 0,
           "total_live": 0, "remaining": 0, "ok": False,
           "status": ""}
    if not db_path.exists() or not _is_db(db_path):
        out["status"] = "The library index does not exist yet."
        return out
    try:
        conn = connect(db_path)
    except sqlite3.Error as e:
        out["status"] = "I could not open the library index (%s)." % e
        return out
    try:
        chunks = _live_chunks(conn)
        out["total_live"] = len(chunks)
        todo = []
        for c in chunks:
            vec = _unpack_floats(c["_embedding_blob"])
            if vec is not None and c["_embedding_hash"] == \
                    _chunk_text_hash(c["prefix"], c["text"]):
                out["already_embedded"] += 1
            else:
                todo.append(c)
        todo = todo[:batch_cap]
        try:
            for start in range(0, len(todo), 32):
                part = todo[start:start + 32]
                texts = [c["prefix"] + " " + c["text"] for c in part]
                if hasattr(embedder, "embed_many"):
                    vecs = embedder.embed_many(texts)
                else:
                    vecs = [embedder(t) for t in texts]
                for chunk, vec in zip(part, vecs):
                    if not vec:
                        continue
                    try:
                        conn.execute(
                            "UPDATE chunks SET embedding=?,"
                            " embedding_hash=? WHERE id=?",
                            (_pack_floats(vec),
                             _chunk_text_hash(chunk["prefix"],
                                              chunk["text"]),
                             chunk["id"]))
                        conn.commit()
                        out["embedded"] += 1
                    except sqlite3.Error:
                        pass
        except Exception as e:
            out["remaining"] = len(todo) - out["embedded"]
            out["status"] = ("Batch embedding stopped early (%s) "
                             "— %d chunks embedded, the rest are "
                             "still searchable by keywords."
                             % (e, out["embedded"]))
            return out
        out["remaining"] = max(0, len(todo) - out["embedded"])
        out["ok"] = True
        out["status"] = ("Embedded %d chunks (%d were already "
                         "embedded, %d still unembedded)."
                         % (out["embedded"],
                            out["already_embedded"], out["remaining"]))
        return out
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Answering — extractive, cited, abstaining, disagreement-aware
# ---------------------------------------------------------------------------

_SENTENCE_BOUNDARY_RE = re.compile(
    r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def _sentences(text):
    """Plain sentences out of a chunk, in order. The boundary
    is punctuation + space + a capital, digit, or quote — so
    "4.1 percent" and "1.8 metres" never split on their
    decimal point (there is no space after it), while "…
    rpm. Keep …" does split. Long fragments are split on
    newlines as a fallback."""
    flat = " ".join((text or "").split())
    if not flat:
        return []
    parts = [p.strip() for p in
             _SENTENCE_BOUNDARY_RE.split(flat) if p.strip()]
    out = []
    for part in parts:
        for line in part.split("\n"):
            line = " ".join(line.split())
            if line:
                out.append(line)
    return out


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday",
             "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june",
           "july", "august", "september", "october", "november",
           "december")
_MONEY_WORDS = frozenset(
    ["much", "many", "cost", "pric", "charg", "quot", "total",
     "amount", "pay", "paid", "per"])
_DATE_WORDS = frozenset(
    ["when", "dat", "day", "month", "year", "due", "end",
     "expir", "deadlin"])
_PHONE_WORDS = frozenset(["phon", "telephon", "mobil", "cell"])
_NUMBER_RE = re.compile(r"\d")
_PHONE_RE = re.compile(r"\+?[\d][\d\s()\-]{5,}\d")


def _has_phone_like(sentence):
    """A phone-like number in the sentence: a run of digits
    with spaces/dashes, at least 7 digits. Dates are stripped
    first — "2026-04-15" is a date, not a phone number."""
    text = _DATE_RE.sub("", sentence)
    for match in _PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) >= 7:
            return True
    return ("phone" in text.lower() or "tel" in text.lower())


_SIZE_WORDS = frozenset(
    ["big", "small", "tall", "wid", "long", "high", "deep",
     "heav", "old", "far", "siz"])
_GENERIC_WORDS = frozenset(
    ["year", "month", "week", "day", "tim", "last", "next"])
_DURATION_WORDS = frozenset(
    ["long", "tim", "tak", "hour", "day", "week", "month",
     "year", "minut"])
_NUMBER_WORDS = ("one", "two", "three", "four", "five", "six",
                 "seven", "eight", "nine", "ten", "eleven",
                 "twelve", "twenty", "thirty")
_DURATION_RE = re.compile(
    r"\b(?:\d+|%s)\s+(?:weeks?|days?|hours?|minutes?|months?|"
    r"years?|seconds?)\b" % "|".join(_NUMBER_WORDS))


def _sentence_score(sentence, query_words, context_words=None):
    """How well one sentence answers the question: shared
    content words, plus a type bonus when the question asks
    for a kind of fact and the sentence contains one — a
    money question and a $ amount, a when-question and a
    date, a how-big/how-long question and a number, a phone
    question and a phone-like number — plus one point when
    the sentence's own file/section names another of the
    question's words ("It covers storm damage" is about the
    insurance because its section says so). The bonuses only
    ever fire on top of at least one NON-GENERIC shared word
    ("year", "month", "last" do not count — a sentence
    sharing only "year" with "what did the roofer charge
    last year" has nothing to say about roofers). A sentence
    scores 2 or more to count as evidence: two shared words,
    or one shared word plus the right kind of fact. One
    shared word alone is how a sentence about the supplier
    gets quoted as if it gave the supplier's phone number."""
    sent_words = set(_content_words(sentence))
    query_set = set(query_words)
    shared = set(query_set & sent_words)
    # Generic time words ("year", "month", "last") are not
    # about anything: a sentence sharing only "year" with
    # "what did the roofer charge last year" has nothing to
    # say about roofers. Only non-generic shared words open
    # the door to a type bonus.
    shared_content = shared - _GENERIC_WORDS
    score = len(shared_content)
    if not shared_content:
        return score
    lowered = sentence.lower()
    if _PHONE_WORDS & query_set:
        # A phone question is answered only by a phone-like
        # thing. It never falls through to the other branches:
        # "invoice number 1042" is a number, not a phone
        # number, and a $ amount is not one either.
        if _has_phone_like(sentence):
            score += 2
        return score
    if (_MONEY_WORDS & query_set
          and (_MONEY_RE.search(sentence)
               or ({"much", "many"} & query_set
                   and _NUMBER_RE.search(sentence)))):
        # "how much / how many" takes a bare number ("2 cups",
        # "6 hens"); "pays / costs / charges / quoted" needs
        # an actual $ amount — "3 hours" is not money, and a
        # "who pays" question must not quote a sentence about
        # hours just because it contains a digit.
        score += 2
    elif (_DATE_WORDS & query_set
          and (_DATE_RE.search(sentence)
               or any(d in lowered for d in _WEEKDAYS)
               or any(m in lowered for m in _MONTHS))):
        score += 2
    elif _SIZE_WORDS & query_set and _NUMBER_RE.search(sentence):
        score += 2
    elif _DURATION_WORDS & query_set and _DURATION_RE.search(
            lowered):
        score += 2
    elif "number" in query_set and _NUMBER_RE.search(sentence):
        score += 2
    context_words = set(context_words or [])
    if context_words & query_set - sent_words:
        score += 1
    return score


def _pick_quotes(chunk, query_words, limit=2):
    """The chunk's best sentences for this question, best
    first, at most `limit`. Only sentences scoring 2 or more
    (see _sentence_score) are evidence; a chunk whose best
    sentence scores below that has nothing to say to this
    question, however on-topic it looks. The chunk's section
    and file name are the sentence's context: a pronoun
    sentence ("It covers storm damage") counts when its
    section names the thing the question asks about."""
    context = _content_words(
        "%s %s" % (chunk.get("section") or "",
                   chunk.get("file_name") or ""))
    scored = []
    for i, sent in enumerate(_sentences(chunk["text"])):
        score = _sentence_score(sent, query_words,
                                context_words=context)
        if score >= 2:
            scored.append((-score, i, sent))
    scored.sort()
    return [sent for _s, _i, sent in scored[:limit]]


def _norm_text(text):
    return " ".join((text or "").lower().split())


def _indexed_folders(db_path):
    """The folders the index actually covers: the parent
    directories of the files in it. What an abstention
    message names — the library that was searched, not the
    config that was written down somewhere else."""
    db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
    try:
        conn = connect(db_path)
        try:
            paths = [r[0] for r in conn.execute(
                "SELECT DISTINCT path FROM files"
                " WHERE status='indexed'")]
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    folders = sorted({str(Path(p).parent) for p in paths})
    return folders


def verify_citations(answer, db_path=None):
    """The citation check, in code: every citation must name a
    chunk that exists as a LIVE chunk in the index, and the
    quoted words must actually appear in that chunk's text.
    Returns (kept_claims, dropped_claims). A citation to a
    chunk that does not support the claim is stripped, and
    the claim with it."""
    db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
    claims = list((answer or {}).get("claims", []))
    if not claims:
        return [], []
    if not db_path.exists() or not _is_db(db_path):
        return [], claims
    try:
        conn = connect(db_path)
    except sqlite3.Error:
        return [], claims
    try:
        live = {}
        for cid, text in conn.execute(
                "SELECT id, text FROM chunks WHERE status='live'"):
            live[cid] = _norm_text(text)
    finally:
        conn.close()
    kept, dropped = [], []
    for claim in claims:
        cid = claim.get("chunk_id")
        quote = _norm_text(claim.get("quote", ""))
        if cid in live and quote and quote in live[cid]:
            kept.append(claim)
        else:
            dropped.append(claim)
    return kept, dropped


def _disagreement_relevant(disagreement, kept, query_words):
    """Is this disagreement about what was asked? All four
    must hold: the best claim is one of the disagreeing
    sentences; it shares something real with the question
    (two non-generic words, or one word of five letters or
    more — "excess" alone is the whole question); the
    question is not asking about a duration ("how much was
    the delivery time" is not a price question, however many
    money words it carries); and no non-disagreeing claim
    shares more with the question than the best claim does
    ("how much notice" is answered by the notice sentence,
    not by the price dispute). Otherwise the disagreement is
    real but irrelevant, and the answer is the claims."""
    if not disagreement or not kept:
        return False
    top = kept[0]
    if not any(top["chunk_id"] == v["chunk_id"]
               and top["quote"] == v["quote"]
               for v in disagreement["values"]):
        return False
    query_set = set(query_words)
    top_shared = (set(_content_words(top["quote"])) & query_set
                  - _GENERIC_WORDS)
    if len(top_shared) < 2 and not any(
            len(w) >= 5 for w in top_shared):
        return False
    if query_set & {"tim", "long"}:
        return False
    top_words = (set(_content_words(top["quote"])) & query_set
                 - _GENERIC_WORDS)
    for claim in kept[1:]:
        if any(claim["chunk_id"] == v["chunk_id"]
               and claim["quote"] == v["quote"]
               for v in disagreement["values"]):
            continue
        other_shared = (set(_content_words(claim["quote"]))
                        & query_set - _GENERIC_WORDS)
        # Only a claim that brings words the best claim does
        # not have competes with it: "The cleaner visits on
        # Tuesdays" shares a subset of what the price sentence
        # already shares, so it is not a rival answer — but
        # "Cancel with two weeks notice" brings "notice" and
        # "cancel", and it is.
        if len(other_shared - top_words) >= 2:
            return False
    return True


def _find_disagreement(hits, query_words):
    """Two files disagreeing about the same thing: distinct $
    amounts (or distinct dates) in sentences about the queried
    item, from DIFFERENT files, both in the top hits — and the
    two sentences must be about the same thing as each other,
    not merely about the question. Two amounts in one file are
    not a disagreement (one file can quote a per-litre price
    and a total in the same sentence), and two amounts from
    unrelated sentences are not one either ($320 for fencing
    does not disagree with $450 for timber). The pair test:
    the two sentences share two content words, or one
    question word of five letters or more ("excess"). Returns
    {"kind", "values": [{value, file, quote, chunk_id}]} or
    None. It reports the disagreement — it never averages it
    or silently picks one."""
    query_set = set(query_words)
    # Candidates: (kind, value, file, sentence, chunk_id) from
    # sentences that are evidence for this question.
    candidates = []
    for hit in hits:
        for sent in _sentences(hit["text"]):
            # A light bar here, not the claim bar: the pair
            # test below is the real guard, and a disagreeing
            # sentence can be terse ("The excess is $250.").
            if not (query_words & set(_content_words(sent))):
                continue
            for kind, regex in (("amount", _MONEY_RE),
                                ("date", _DATE_RE)):
                for value in regex.findall(sent):
                    candidates.append(
                        (kind, value, hit["file_name"], sent,
                         hit["id"]))
    for kind in ("amount", "date"):
        items = [c for c in candidates if c[0] == kind]
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                _k1, v1, f1, s1, c1 = items[i]
                _k2, v2, f2, s2, c2 = items[j]
                if v1 == v2 or f1 == f2:
                    continue
                shared = (set(_content_words(s1))
                          & set(_content_words(s2)))
                long_shared = {w for w in shared & query_set
                               if len(w) >= 5}
                if len(shared) >= 2 or long_shared:
                    return {"kind": kind, "values": [
                        {"value": v1, "file": f1, "quote": s1,
                         "chunk_id": c1},
                        {"value": v2, "file": f2, "quote": s2,
                         "chunk_id": c2}]}
    return None


def ask(db_path, query, top_k=DEFAULT_TOP_K, embedder=None,
        config=None, graph_path=None, graph_on=None):
    """Answer a question from the library only. Returns a dict:

      {"answer": str, "abstained": bool, "claims": [...],
       "citations": [...], "disagreement": dict|None,
       "method": str, "status": str, "sources_checked": int,
       "graph": dict|None}

    A claim is {"quote", "file", "section", "page", "date",
    "chunk_id"}. The answer is extractive: quotes verbatim
    from retrieved chunks, each with its citation. If the
    files do not have it, the answer is exactly "I don't have
    that in your documents." — never a guess. Never raises.

    The graph leg (Stage 4 S3): with the knowledge_graph
    switch ON (or graph_on=True), a question that names an
    entity in the document graph is answered by walking
    links — every claim traced to its source passage — and
    the answer says so ("From the document graph:"). The
    graph's own bar is entity-found plus live claims; the
    keyword leg's abstention gate does not apply to it,
    because every graph claim is already traced to a passage.
    The graph answer never touches memory: "graph" carries
    the walk, and the library's own claims stay empty when
    the graph answers alone."""
    db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
    config = config or load_config()
    folders = config.get("folders", [])
    out = {"answer": "", "abstained": True, "claims": [],
           "citations": [], "disagreement": None,
           "method": "keyword-only", "status": "",
           "sources_checked": 0, "graph": None}
    if not query or not query.strip():
        out["answer"] = "Ask me something about your documents."
        out["status"] = "No question was asked."
        return out
    found = search(db_path, query, top_k=top_k, embedder=embedder)
    out["method"] = found.get("method", "keyword-only")
    out["status"] = found.get("status", "")
    try:
        conn = connect(db_path)
        try:
            out["sources_checked"] = conn.execute(
                "SELECT COUNT(*) FROM chunks WHERE status='live'"
                ).fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        out["sources_checked"] = 0
    hits = found.get("hits", [])
    # The graph leg, first: it walks links, not keywords, so
    # it can answer a question the keyword leg abstains on —
    # and it answers from the same files. A graph failure is
    # a missing leg, never a broken answer.
    if graph_on is not False:
        try:
            from tools import doc_graph as dgmod
            if graph_on is None:
                graph_on = dgmod.knowledge_graph_enabled()
            if graph_on:
                gpath = graph_path or _graph_path_for_ask()
                for ent in dgmod.extract_entities(query)[0]:
                    candidate = dgmod.answer_about(
                        gpath, ent["label"])
                    if candidate["found"]:
                        out["graph"] = candidate
                        out["citations"] = list(
                            candidate["citations"])
                        out["method"] = "graph"
                        out["abstained"] = False
                        out["answer"] = (
                            "From the document graph:\n"
                            + candidate["answer"])
                        out["status"] = (
                            "Walked links from %s: %s "
                            "(%d keyword passage(s) also "
                            "matched)." % (
                                ent["label"],
                                candidate["status"],
                                len(hits)))
                        return out
        except Exception:
            pass
    searched_in = ", ".join(_indexed_folders(db_path)) or \
        ", ".join(folders) or "the library"
    if not hits:
        out["answer"] = (
            "I don't have that in your documents. I searched "
            "%d passages in %s and nothing matched."
            % (out["sources_checked"], searched_in))
        return out
    # The abstention gate, in code: the best chunk must clear
    # both floors — a real rank in a leg AND a real overlap or
    # meaning. Below it, the least-bad match is not an answer.
    best = hits[0]
    clears_rank = best.get("rrf", 0.0) >= ABSTAIN_RRF_FLOOR
    clears_meaning = best.get("keyword_overlap", 0) >= 1 or \
        best.get("cosine", 0.0) >= ABSTAIN_COSINE_FLOOR
    if not (clears_rank and clears_meaning):
        out["answer"] = (
            "I don't have that in your documents. The closest "
            "passages were not close enough to answer from — "
            "I searched %d passages in %s."
            % (out["sources_checked"], searched_in))
        out["status"] = ("Abstained: best chunk cleared neither "
                         "the rank floor nor the meaning floor.")
        return out
    query_words = set(_content_words(query))
    claims = []
    for hit in hits[:3]:
        if len(claims) >= 4:
            break
        for quote in _pick_quotes(hit, query_words):
            if len(claims) >= 4:
                break
            claims.append({
                "quote": quote,
                "file": hit["file_name"],
                "section": hit.get("section") or "",
                "page": hit.get("page"),
                "date": hit.get("file_date") or "",
                "chunk_id": hit["id"],
            })
    if not claims:
        out["answer"] = (
            "I don't have that in your documents. The passages "
            "I found were on the topic but did not contain the "
            "answer.")
        out["status"] = ("Abstained: passages on topic, answer "
                         "not in them.")
        return out
    # Citation check in code, before anything reaches the user.
    kept, dropped = verify_citations(
        {"claims": claims}, db_path=db_path)
    if not kept:
        out["answer"] = (
            "I don't have that in your documents. I found "
            "passages, but none of them checked out as a "
            "citation I could stand behind.")
        out["status"] = ("Abstained: every drafted claim failed "
                         "the citation check (%d dropped)."
                         % len(dropped))
        return out
    disagreement = _find_disagreement(hits, query_words)
    lines = []
    if disagreement and not _disagreement_relevant(
            disagreement, kept, query_words):
        # The disagreement is real but not about what was
        # asked ("what day does the cleaner visit" does not
        # need the $60-vs-$65 price dispute) — the answer is
        # the claims, as usual.
        disagreement = None
    if disagreement:
        out["disagreement"] = disagreement
        kind_word = "amounts" if disagreement["kind"] == "amount" \
            else "dates"
        lines.append(
            "Your documents disagree on the %s — here is what "
            "each one says:" % kind_word)
        for item in disagreement["values"]:
            lines.append(
                '  "%s" — %s' % (item["quote"], item["file"]))
        lines.append(
            "I am not picking one over the other — both are "
            "quoted above, so you can see for yourself.")
    else:
        for claim in kept:
            cite = claim["file"]
            if claim.get("section"):
                cite += ", %s" % claim["section"]
            if claim.get("page"):
                cite += ", p. %s" % claim["page"]
            if claim.get("date"):
                cite += ", %s" % claim["date"]
            lines.append('"%s" — %s' % (claim["quote"], cite))
    if dropped:
        lines.append(
            "(%d passage%s did not check out as a citation and "
            "was left out.)" % (len(dropped),
                                "s" if len(dropped) != 1 else ""))
    out["answer"] = "\n".join(lines)
    out["abstained"] = False
    out["claims"] = kept
    out["citations"] = [{
        "chunk_id": c["chunk_id"], "file": c["file"],
        "section": c["section"], "page": c["page"],
        "date": c["date"], "quote": c["quote"]} for c in kept]
    return out


def library_status(db_path=None, config=None, models_dir=None):
    """Plain facts about the library, for the CLI, the GUI,
    and diagnostics. Every field comes from the real disk,
    never from a guess. Never raises."""
    db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
    config = config or load_config()
    info = {"folders": list(config.get("folders", [])),
            "db": str(db_path), "exists": False, "files": 0,
            "indexed": 0, "not_indexed": 0, "chunks": 0,
            "embedded_chunks": 0, "fts5": False,
            "switch_on": ask_my_files_enabled(),
            "file_status": []}
    if not db_path.exists() or not _is_db(db_path):
        info["status"] = ("The library index does not exist yet "
                          "— run a scan first.")
        return info
    info["exists"] = True
    try:
        conn = connect(db_path)
        try:
            meta = _read_meta(conn)
            info["fts5"] = meta.get("fts5") == "1"
            counts = dict(conn.execute(
                "SELECT status, COUNT(*) FROM files GROUP BY status"))
            info["files"] = sum(counts.values())
            info["indexed"] = counts.get("indexed", 0)
            info["not_indexed"] = counts.get("not-indexed", 0)
            info["chunks"] = conn.execute(
                "SELECT COUNT(*) FROM chunks WHERE status='live'"
                ).fetchone()[0]
            info["embedded_chunks"] = conn.execute(
                "SELECT COUNT(*) FROM chunks WHERE status='live'"
                " AND embedding IS NOT NULL").fetchone()[0]
            info["file_status"] = [
                {"path": r[0], "name": r[1], "status": r[2],
                 "reason": r[3] or "", "converter": r[4] or "",
                 "date": r[5] or ""}
                for r in conn.execute(
                    "SELECT path, name, status, reason, converter,"
                    " file_date FROM files ORDER BY path")]
        finally:
            conn.close()
    except sqlite3.Error as e:
        info["error"] = str(e)
        return info
    info["status"] = (
        "%d files indexed (%d passages, %d with a meaning "
        "vector), %d not indexed, in %d folders."
        % (info["indexed"], info["chunks"],
           info["embedded_chunks"], info["not_indexed"],
           len(info["folders"])))
    return info


# ---------------------------------------------------------------------------
# Chat branch (audit gap 1) — Ask my files reachable from chat
# ---------------------------------------------------------------------------
# A document question in chat reaches the library instead of
# falling through to the brain. Detection is deliberately
# narrow: a miss the wrong way sends a general question to
# the library, which would answer "I don't have that in your
# documents" for something the brain could have answered. A
# miss the other way just means the brain answers, as today.

_LIBRARY_PHRASES = (
    "my documents", "my document", "my files", "my papers",
    "my notes", "my library", "the library", "in the document",
    "in a document", "this document", "that document",
    "the document", "according to my", "check my",
    "look in my", "search my", "find in my", "in my folder",
    "my folder", "ask my files", "from my files",
    "in the files", "my file", "the file",
)

# A question, or a plain request to look something up — a
# statement ("I put the fence quote in my documents") is not.
_QUESTION_OPENERS = (
    "what", "where", "when", "which", "who", "whom", "whose",
    "why", "how", "does", "do", "did", "is", "are", "can",
    "could", "would", "should", "tell me", "check", "look",
    "search", "find", "ask", "show me", "give me",
)

# Doing things to the library is not a question — the Library
# section on the Memory tab does the doing.
_LIBRARY_OPERATIONS = (
    "scan", "index", "add a folder", "add folder",
    "remove a folder", "remove folder", "list the folders",
    "list folders", "list my folders",
)


def _looks_like_question(text):
    """A question mark, or an opening word that asks or looks
    something up. A plain statement never counts. Forgiving
    (Nov 14): an address before the opening word ("please,
    what does the fence quote say") is stripped and the
    openers checked again — but only as a fallback, so the
    strip never eats a real opener ("can you scan ...") or
    the trailing "?" the first check reads."""
    low = " ".join((text or "").lower().split())
    if not low:
        return False
    if low.endswith("?"):
        return True
    for opener in _QUESTION_OPENERS:
        if low == opener or low.startswith(opener + " "):
            return True
    stripped = re.sub(r"^(?:please[ ,]+|hey[ ,]+|wren[ ,]+)+",
                      "", low)
    if stripped != low:
        for opener in _QUESTION_OPENERS:
            if stripped == opener or stripped.startswith(opener + " "):
                return True
    return False


def _normalise_name(name):
    """A file name the way an owner says it: lower case,
    dashes and underscores as spaces, one space between
    words."""
    return " ".join(name.lower().replace("-", " ")
                    .replace("_", " ").split())


def _indexed_file_stems(db_path=None, config=None):
    """Normalised file-name stems actually in the index
    ("fence quote" from fence-quote.pdf). An unreadable or
    missing index is an empty list, never a crash."""
    try:
        info = library_status(db_path=db_path, config=config)
    except Exception:
        return []
    stems = []
    for item in info.get("file_status", []):
        name = item.get("name") or ""
        stem = name.rsplit(".", 1)[0] if "." in name else name
        stem = _normalise_name(stem)
        if stem:
            stems.append(stem)
    return stems


def _is_bare_operation(low):
    """A turn that is only an operation on the library, with
    nothing left to ask about — "scan my library" does the
    scan, it does not ask a question. "Scan my documents for
    the fence quote" has a question left over, so it is not
    bare."""
    for op in _LIBRARY_OPERATIONS:
        if op in low:
            rest = " ".join(low.replace(op, " ", 1).split())
            if len(rest.split()) <= 3:
                return True
    return False


def is_document_question(text, db_path=None, config=None):
    """True only when the turn is clearly a question about the
    owner's documents/library:

    * it names the library in plain words ("what does my
      document say about the fence?"), or
    * it asks about a file that is actually in the index
      ("what does the fence quote say?" — with a file called
      fence quote in the library).

    A short or one-word file name never counts on its own:
    "what is the tax rate?" is a general question even when a
    file called tax.txt exists. A statement, a teaching turn,
    and a bare library operation are never document questions.
    Never raises."""
    try:
        if not text or not text.strip():
            return False
        low = " ".join(text.lower().split())
        if low.startswith(("remember", "note that",
                           "i taught you")):
            return False
        if _is_bare_operation(low):
            return False
        if not _looks_like_question(low):
            return False
        if any(phrase in low for phrase in _LIBRARY_PHRASES):
            return True
        for stem in _indexed_file_stems(db_path, config):
            words = stem.split()
            if (len(words) >= 2 or len(stem) >= 8) and \
                    stem in low:
                return True
        return False
    except Exception:
        return False


def handle_chat_turn(text, db_path=None, config=None,
                     switch_on=None):
    """Answer a document question in chat from the library.
    Returns the reply string, or None when the turn is not a
    document question, or the switch is off — either way the
    turn falls through to the brain, as today. ``switch_on``
    may be given by the caller (the chat paths already hold
    the switches); otherwise the switches file is read.
    Never raises: a library failure is a plain
    sentence, never a crash — and never handed to the brain
    to guess at."""
    try:
        if switch_on is None:
            filed_switches = _read_switches()
            switch_on = bool(
                filed_switches.get("ask_my_files", False))
        if not switch_on:
            return None
        if not is_document_question(text, db_path=db_path,
                                    config=config):
            return None
        result = ask(db_path, text)
        answer = result.get("answer") or ""
        if not answer:
            answer = "I don't have that in your documents."
        return answer
    except Exception as e:
        return ("I could not check your documents just now "
                "(%s) — nothing was changed."
                % e.__class__.__name__)


# ---------------------------------------------------------------------------
# Stage 2 S6 — Scan-and-file: the filing half on top of the library
# ---------------------------------------------------------------------------
# The reading half already exists (extract_text + scan_library +
# the OCR backstop _pdf_ocr). The filing half is here:
#
#   * auto-tagging (tax / receipt / contract / medical) by
#     deterministic rules — correspondent + date + wording. A
#     tag it cannot determine stays untagged and says so;
#     nothing is ever guessed.
#   * searchable-PDF output: the filed copy is a searchable PDF
#     (a real text layer, written stdlib-only) plus a plain-text
#     copy, with tags. The original file is kept alongside the
#     text, always — copied byte for byte, verified by sha256,
#     never replaced, never discarded.
#   * confirmation flow: amounts, dates, and account numbers
#     are shown back for confirmation, never trusted silently.
#     The numbers carry the S5 OCR confidence (tools/vision.py
#     ocr_words + tools/blind_modes.py SAFETY_MIN): a
#     low-confidence number is flagged and spelled out, and
#     confirmation is always on — even a confident number is
#     shown back before anything is filed. Nothing is filed
#     without the owner's yes.
#   * inputs are files on disk: a scan folder the owner points
#     at, plus the library's existing add-folder flow. Camera
#     capture (phone) and flatbed capture (PC) are NOT built
#     here — capture_sources() says so plainly; they are
#     device-gated inputs for her T430 / phone.
#   * Docling vs MarkItDown (Q16, open): decision 51 already
#     settled Docling as a queued background job with a lighter
#     fallback for quick reads. Neither is installed in this
#     sandbox (available_readers() proves it), so the queued-job
#     shape is what is built here — queue_docling_job() records
#     a job that waits for the device — and measure_readers()
#     measures whichever readers ARE installed on a test set.
#
# Papers include bank and medical letters. They stay LOCAL, in
# backup, never uploaded anywhere: this module makes no network
# call at all, and filed papers are plain files under the
# owner's Documents folder.
#
# Filed papers are excluded from proactive surfacing. The
# surfacing paths (think tick, interests, follow-ups, day
# review, curiosity) never read this module — grep
# document_library across tools/ to prove it — and the one
# on-demand path that quotes papers in chat (handle_chat_turn)
# only quotes when ask_my_files is on. The library never
# writes a memory row, so a filed paper can never surface as
# a "remembered" fact either.
#
# No new switch: scan-and-file rides the existing ask_my_files
# switch, default OFF. The library is never read when it is
# off, and scan/confirm refuse while it is off.
#
# Never raises on the public functions: a failure is a dict
# with ok False and a plain reason, never a crash.

import shutil as _shutil

SCAN_TAGS = ("tax", "receipt", "contract", "medical")

IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp",
    ".gif", ".webp",
}

# A number from OCR is only ever stated as fact when its
# confidence is at/above this — the S5 safety bar
# (tools/blind_modes.py SAFETY_MIN). Imported lazily so this
# module stays stdlib-only at import time; the fallback is
# the same number, written down here so a missing import
# never silently lowers the bar.
SAFETY_MIN_FALLBACK = 85

_blindmod = None


def _blind_helpers():
    """tools.blind_modes, or None when it cannot be imported.
    Cached — the import is attempted once."""
    global _blindmod
    if _blindmod is None:
        try:
            from tools import blind_modes as _bm
            _blindmod = _bm
        except Exception:
            _blindmod = False
    return _blindmod or None


def _safety_min():
    """The confidence bar for stating a number as fact."""
    mod = _blind_helpers()
    if mod is not None:
        return int(getattr(mod, "SAFETY_MIN", SAFETY_MIN_FALLBACK))
    return SAFETY_MIN_FALLBACK


def _spell(word):
    """Spell a word out (digits by name) — a low-confidence
    number is spelled, never stated. Falls back to the plain
    word when blind_modes cannot be imported."""
    mod = _blind_helpers()
    if mod is not None:
        return mod.spell_word(word)
    return " ".join(list(str(word)))


# -- tag rules: (tag, [(pattern, weight, label), ...]) ---------
# A strong pattern (weight 2) alone tags the paper; two weak
# patterns (weight 1 each) together do the same. A single weak
# pattern never tags anything on its own — that is the
# never-guess line. Evidence is the matched wording itself,
# so the owner can see why a tag was given.
_TAG_RULES = (
    ("tax", (
        (r"\b(internal revenue service|irs|hmrc|inland revenue)\b", 2, "tax authority"),
        (r"\b(w-?2|1099|1040|self[ -]assessment|tax return|tax year|tax assessment)\b", 2, "tax form"),
        (r"\btax (due|owed|refund|bill|payable)\b", 2, "tax amount"),
        (r"\btax\b", 1, "tax"),
        (r"\btaxable\b", 1, "taxable"),
        (r"\bdeduction\b", 1, "deduction"),
        (r"\bfiscal\b", 1, "fiscal"),
        (r"\btaxpayer\b", 1, "taxpayer"),
    )),
    ("receipt", (
        (r"\breceipt\b", 2, "receipt"),
        (r"\b(change due|amount tendered|cash back|balance due)\b", 2, "payment line"),
        (r"\bthank you for (your|shopping|your purchase)\b", 2, "thanks for shopping"),
        (r"\btotal\s*[:\-]?\s*[$£€]", 2, "total amount"),
        (r"\bpaid\b", 1, "paid"),
        (r"\bpurchase\b", 1, "purchase"),
        (r"\bsubtotal\b", 1, "subtotal"),
        (r"\bpayment received\b", 1, "payment received"),
        (r"\bamount due\b", 1, "amount due"),
    )),
    ("contract", (
        (r"\b(contract|agreement)\b", 2, "contract"),
        (r"\bhereby agree[sd]?\b", 2, "hereby agree"),
        (r"\bparty of the (first|second) part\b", 2, "party of the first/second part"),
        (r"\bterms and conditions\b", 2, "terms and conditions"),
        (r"\bsignatures?\b", 2, "signature"),
        (r"\bparties\b", 1, "parties"),
        (r"\bclause\b", 1, "clause"),
        (r"\bobligation\b", 1, "obligation"),
        (r"\bhereinafter\b", 1, "hereinafter"),
        (r"\bwitnesseth\b", 1, "witnesseth"),
        (r"\bhereby\b", 1, "hereby"),
    )),
    ("medical", (
        (r"\b(prescription|diagnosis|patient|pharmacy|clinic|hospital|medical record|general practitioner)\b", 2, "medical wording"),
        (r"\bnhs\b", 2, "NHS"),
        (r"\bdosage\b", 2, "dosage"),
        (r"\btreatment\b", 1, "treatment"),
        (r"\bappointment\b", 1, "appointment"),
        (r"\bdose\b", 1, "dose"),
        (r"\bmg\b", 1, "mg"),
        (r"\bsymptoms?\b", 1, "symptom"),
        (r"\breferral\b", 1, "referral"),
        (r"\bblood pressure\b", 1, "blood pressure"),
        (r"\bdoctor\b", 1, "doctor"),
    )),
)

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11,
    "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4,
    "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
    "oct": 10, "nov": 11, "dec": 12,
}

_DATE_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_DMY_RE = re.compile(
    r"\b(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\b")
_DATE_MDY_RE = re.compile(
    r"\b([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})\b")
_DATE_NUM_RE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b")

_AMOUNT_RE = re.compile(
    r"[$£€]\s?\d[\d,]*(?:\.\d{2})?"
    r"|\b\d[\d,]*(?:\.\d{2})?\s?(?:dollars|pounds|euros|usd|gbp|eur)\b",
    re.IGNORECASE)
_ACCOUNT_RE = re.compile(
    r"\b(?:account(?:\s+no\.?|\s+number)?|sort\s+code|iban)"
    r"\s*[:#]?\s*([A-Z]{2}\d{2}[A-Z0-9]{11,}|[\d][\d\- ]{5,})\b",
    re.IGNORECASE)
_ACCOUNT_BARE_RE = re.compile(r"\b\d{6,}\b")


def _read_switches(switches_path=None):
    """The switches file as a dict, or {} when it cannot be
    read — missing reads as off, never as on."""
    path = Path(switches_path) if switches_path else \
        SELF_DIR / "switches.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _scan_allowed(switches=None, switches_path=None):
    """(ok, reason): scan-and-file runs only when ask_my_files
    is ON. Master off stops it too."""
    if switches is None:
        switches = _read_switches(switches_path)
    switches = switches or {}
    if not switches.get("master", True):
        return False, "Master switch is OFF — tools are off. Turn the Master switch on in the Switches tab."
    if not switches.get("ask_my_files"):
        return False, ("Ask my files is OFF — turn on the "
                       "ask_my_files switch first. The library "
                       "never reads your files while it is off.")
    return True, ""


def may_surface_library(switches=None, switches_path=None):
    """True only when filed-paper content may be surfaced at
    all: ask_my_files ON, master ON. The
    surfacing paths (think tick, interests, follow-ups, day
    review, curiosity) never read the library in the first
    place, and the one on-demand path that quotes papers in
    chat (handle_chat_turn) checks this before answering."""
    if switches is None:
        switches = _read_switches(switches_path)
    switches = switches or {}
    if not switches.get("master", True):
        return False
    return bool(switches.get("ask_my_files"))


# -- tagging ----------------------------------------------------

def _tag_scores(text):
    """{tag: (score, [evidence phrases])} for the text."""
    scores = {}
    for tag, rules in _TAG_RULES:
        total = 0
        evidence = []
        for pattern, weight, label in rules:
            try:
                found = re.findall(pattern, text,
                                   flags=re.IGNORECASE)
            except re.error:
                continue
            if not found:
                continue
            total += weight
            hit = found[0]
            if isinstance(hit, tuple):
                hit = next((h for h in hit if h), "")
            evidence.append(str(hit).strip().lower() or label)
        if total:
            seen = []
            for item in evidence:
                if item and item not in seen:
                    seen.append(item)
            scores[tag] = (total, seen[:5])
    return scores


def _extract_correspondent(text):
    """Who the paper is from: an explicit From:/Sender: line
    first, else the letterhead — the first line, when it reads
    like a name or an organisation and not a sentence. None
    when nothing reads like a sender; never guessed."""
    for line in (text or "").splitlines():
        stripped = line.strip()
        low = stripped.lower()
        for prefix in ("from:", "sender:", "from "):
            if low.startswith(prefix):
                name = stripped[len(prefix):].strip(" -")
                if name:
                    return name[:120]
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if len(stripped) > 60 or len(stripped) < 3:
            break
        if stripped.endswith((".", "!", "?", ":", ",")):
            break
        words = stripped.split()
        if len(words) < 2:
            break
        titled = [w for w in words
                  if w[:1].isupper() or w in ("&", "and", "of",
                                              "the", "Ltd", "Inc",
                                              "LLC", "Co.")]
        if len(titled) >= len(words) - 1 and len(titled) >= 2:
            return stripped
        break
    return None


def _extract_date(text):
    """The paper's date: {"as_written", "normalized"} or None.
    A month-name or ISO date normalises to YYYY-MM-DD; a
    numeric date (12/03/2026) is shown as written only — day
    and month cannot be told apart, so it is never converted.
    The first date in the text wins: letters date at the top."""
    if not text:
        return None
    m = _DATE_ISO_RE.search(text)
    if m:
        return {"as_written": m.group(0),
                "normalized": m.group(0)}
    m = _DATE_DMY_RE.search(text)
    if m:
        month = _MONTHS.get(m.group(2).lower())
        if month:
            return {"as_written": m.group(0),
                    "normalized": "%s-%02d-%02d"
                    % (m.group(3), month, int(m.group(1)))}
    m = _DATE_MDY_RE.search(text)
    if m:
        month = _MONTHS.get(m.group(1).lower())
        if month:
            return {"as_written": m.group(0),
                    "normalized": "%s-%02d-%02d"
                    % (m.group(3), month, int(m.group(2)))}
    m = _DATE_NUM_RE.search(text)
    if m:
        return {"as_written": m.group(0), "normalized": None}
    return None


def tag_document(text, file_name=""):
    """Tag one paper, deterministically. Returns {"tags",
    "evidence", "correspondent", "date", "untagged_reason"}.

    A tag needs a score of 2 — one strong wording, or two
    weak ones. One weak wording alone never tags. A paper
    with no tag keeps "untagged_reason" instead: what it is
    was not determined, and is said so, never guessed. The
    file name counts too: a file called "tax-return-2025.pdf"
    carries the wording in its name."""
    haystack = "%s\n%s" % (file_name or "", text or "")
    scores = _tag_scores(haystack)
    tags = []
    evidence = {}
    for tag in SCAN_TAGS:
        score, phrases = scores.get(tag, (0, []))
        if score >= 2:
            tags.append(tag)
            evidence[tag] = phrases
    correspondent = _extract_correspondent(text or "")
    date = _extract_date(text or "")
    reason = None
    if not tags:
        reason = ("No tax, receipt, contract or medical "
                  "wording found — left untagged, never guessed.")
    return {"tags": tags, "evidence": evidence,
            "correspondent": correspondent, "date": date,
            "untagged_reason": reason}


# -- numbers with confidence ------------------------------------

def _words_text(words):
    """OCR words joined back into reading-order text, one line
    per line, using the (block, par, line) grouping."""
    lines = []
    current = None
    for word in words or []:
        key = (word.get("block"), word.get("par"),
               word.get("line"))
        if key != current:
            lines.append([])
            current = key
        lines[-1].append(word.get("text", ""))
    return "\n".join(" ".join(line) for line in lines)


def _word_conf_map(words):
    """{normalised word text: lowest confidence seen}. The
    lowest is the honest one when a word appears twice. A
    word is also split into its alphanumeric tokens ("$42.50"
    maps "42" and "50" too), so a number made of part of one
    OCR word still finds its confidence."""
    conf_map = {}
    for word in words or []:
        conf = word.get("conf")
        if conf is None:
            continue
        raw = (word.get("text", "") or "").strip().lower()
        keys = {raw.strip(".,:;!?()[]\"'")}
        keys |= set(re.findall(r"[a-z0-9]+", raw))
        for key in keys:
            if not key:
                continue
            if key not in conf_map or conf < conf_map[key]:
                conf_map[key] = conf
    return conf_map


def _number_confidence(value, conf_map):
    """The confidence of one number from its OCR words: the
    lowest confidence among the words that make it up. None
    when a word was never scored — unscored is not trusted."""
    if conf_map is None:
        return None
    tokens = re.findall(r"[A-Za-z0-9]+", value.lower())
    confs = []
    for token in tokens:
        if token in conf_map:
            confs.append(conf_map[token])
        elif token.isdigit():
            # A multi-digit token may have been read as
            # separate digits ("4 2 5 0"); take the lowest
            # digit confidence when every digit was scored.
            digits = [conf_map[d] for d in token
                      if d in conf_map]
            if len(digits) == len(token):
                confs.extend(digits)
            else:
                return None
        else:
            return None
    if not confs:
        return None
    return min(confs)


def extract_numbers(text, ocr_words=None):
    """Amounts, dates, and account numbers in the text, each
    with its confidence. Returns a list of {"kind", "value",
    "confidence", "source", "flagged"}.

    source is "ocr" when ocr_words were given (confidence is
    tesseract's per-word score, lowest word wins) or
    "text-layer" when the text came from a born-digital file
    (the characters are exact — confidence None, flagged
    False — but the number is still shown back for
    confirmation; confirmation is always on, never silent).
    flagged is True only for an OCR number at/below the S5
    safety bar, or one tesseract could not score: that number
    is spelled out and flagged, never stated as fact."""
    text = text or ""
    conf_map = _word_conf_map(ocr_words) \
        if ocr_words is not None else None
    source = "ocr" if ocr_words is not None else "text-layer"
    taken = []
    found = []

    def _overlaps(start, end):
        return any(start < e and end > s for s, e in taken)

    def _add(kind, value, start, end):
        if _overlaps(start, end):
            return
        taken.append((start, end))
        conf = None
        if source == "ocr":
            conf = _number_confidence(value, conf_map)
        flagged = (source == "ocr"
                   and (conf is None or conf < _safety_min()))
        found.append({"kind": kind, "value": value,
                      "confidence": conf, "source": source,
                      "flagged": flagged})

    for m in _AMOUNT_RE.finditer(text):
        _add("amount", m.group(0).strip(), m.start(), m.end())
    for pattern in (_DATE_ISO_RE, _DATE_DMY_RE, _DATE_MDY_RE,
                    _DATE_NUM_RE):
        for m in pattern.finditer(text):
            _add("date", m.group(0).strip(), m.start(), m.end())
    for m in _ACCOUNT_RE.finditer(text):
        _add("account", m.group(0).strip(), m.start(), m.end())
    for m in _ACCOUNT_BARE_RE.finditer(text):
        _add("account", m.group(0).strip(), m.start(), m.end())
    return found


def render_number(number):
    """One number as plain words, with its confidence stated
    honestly. A low-confidence or unscored OCR number is
    spelled out digit by digit and flagged — never stated as
    fact. A text-layer number states its characters and that
    they came from the file itself, not a guess."""
    value = number.get("value", "")
    kind = number.get("kind", "number")
    conf = number.get("confidence")
    source = number.get("source", "text-layer")
    if number.get("flagged"):
        if conf is None:
            conf_text = ("I could not score how clearly this "
                         "was read")
        else:
            conf_text = "confidence %.0f%%" % conf
        return ("%s %s — %s, so I am not sure about it. "
                "Spelled out: %s. Get a second check before "
                "acting on it."
                % (kind, value, conf_text, _spell(value)))
    if source == "ocr" and conf is not None:
        return "%s %s (confidence %.0f%%)" % (kind, value, conf)
    if source == "ocr":
        return ("%s %s (read from the scan; confidence "
                "unknown)" % (kind, value))
    return "%s %s (from the file itself)" % (kind, value)


# -- searchable-PDF output (stdlib only) ------------------------

def _pdf_escape(text):
    """Escape a string for a PDF literal: backslash and
    parentheses, and anything outside printable Latin-1
    becomes '?' rather than a broken byte."""
    out = []
    for ch in text:
        if ch in ("\\", "(", ")"):
            out.append("\\" + ch)
        elif 32 <= ord(ch) <= 126:
            out.append(ch)
        else:
            out.append("?")
    return "".join(out)


def _wrap_lines(text, width=95):
    """The text as display lines, paragraphs kept, long lines
    wrapped. No word is ever dropped to make it fit."""
    import textwrap
    lines = []
    for para in (text or "").split("\n"):
        if not para.strip():
            lines.append("")
        else:
            lines.extend(textwrap.wrap(para, width=width,
                                       replace_whitespace=False,
                                       drop_whitespace=False)
                         or [""])
    return lines


def _write_searchable_pdf(path, text, title="", keywords=()):
    """Write a searchable PDF: the text as a real text layer
    (Helvetica, one built-in font — nothing to embed, nothing
    to download), plus the title and tags in the document
    info, so a reader can find it by its tags. Stdlib only.
    Returns True when the file landed and reads back
    non-empty."""
    lines = _wrap_lines(text)
    per_page = 45
    pages = [lines[i:i + per_page]
             for i in range(0, len(lines), per_page)] or [[]]
    objects = []  # (number, bytes) in order
    # 1: catalog, 2: pages, 3: font.
    page_kids = []
    contents_ids = []
    obj_no = 4
    for _page in pages:
        page_kids.append(obj_no)
        contents_ids.append(obj_no + 1)
        obj_no += 2
    info_no = obj_no
    objects.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    objects.append((2, b"<< /Type /Pages /Kids [%s] /Count %d >>"
                    % (" ".join("%d 0 R" % k for k in page_kids)
                       .encode("ascii"), len(pages))))
    objects.append((3, b"<< /Type /Font /Subtype /Type1"
                       b" /BaseFont /Helvetica"
                       b" /Encoding /WinAnsiEncoding >>"))
    for page_lines, page_id, content_id in zip(
            pages, page_kids, contents_ids):
        objects.append((page_id,
                        b"<< /Type /Page /Parent 2 0 R"
                        b" /MediaBox [0 0 612 792]"
                        b" /Resources << /Font << /F1 3 0 R >> >>"
                        b" /Contents %d 0 R >>" % content_id))
        stream_lines = [b"BT /F1 11 Tf 54 740 Td 14 TL"]
        for line in page_lines:
            stream_lines.append(
                b"(%s) Tj T*" % _pdf_escape(line).encode(
                    "latin-1", errors="replace"))
        stream_lines.append(b"ET")
        stream = b"\n".join(stream_lines)
        objects.append((content_id,
                        b"<< /Length %d >>\nstream\n%s\nendstream"
                        % (len(stream), stream)))
    info = ("<< /Title (%s) /Subject (Filed paper — searchable "
            "copy) /Keywords (%s) /Creator (Wren scan-and-file) >>"
            % (_pdf_escape(title or "Filed paper"),
               _pdf_escape(", ".join(keywords or []))))
    objects.append((info_no, info.encode("latin-1",
                                         errors="replace")))
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for number, body in objects:
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number
        out += body
        out += b"\nendobj\n"
    xref_pos = len(out)
    total = max(offsets) + 1
    out += b"xref\n0 %d\n" % total
    out += b"0000000000 65535 f \n"
    for number in range(1, total):
        out += b"%010d 00000 n \n" % offsets.get(number, 0)
    out += (b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\n"
            % (total, info_no))
    out += b"startxref\n%d\n%%%%EOF\n" % xref_pos
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes(out))
    except OSError:
        return False
    try:
        back, _spans = _pdf_stdlib(path)
        return bool(back and back.strip())
    except Exception:
        return False


# -- filing -----------------------------------------------------

def _file_slug(source_path, date=None):
    """A filed file's stem: the source name, cleaned, plus
    the paper's date when known, plus a short hash of the
    source path so two papers with the same name never
    collide."""
    stem = Path(source_path).stem or "paper"
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", stem).strip("-")
    cleaned = cleaned[:60] or "paper"
    date_part = ""
    if date and date.get("normalized"):
        date_part = "-" + date["normalized"]
    digest = hashlib.sha256(
        str(Path(source_path)).encode("utf-8")).hexdigest()[:8]
    return "%s%s-%s" % (cleaned, date_part, digest)


def file_paper(source_path, text, tags, filed_dir=None,
               correspondent=None, date=None, numbers=None,
               record_extra=None):
    """File one paper: the searchable PDF + the plain-text
    copy + the original kept alongside, plus a filing record.
    The source file is never modified. The original is copied
    byte for byte and its sha256 verified against the source
    — a copy that does not match is not filed. Returns
    {"ok", "slug", "pdf", "text", "original", "record",
    "record_data"} or {"ok": False, "error": reason}."""
    try:
        source = Path(source_path)
        if not source.is_file():
            return {"ok": False,
                    "error": "I could not find that file: %s"
                             % source_path}
        if is_system_path(source):
            return {"ok": False,
                    "error": "%s is in a system folder — Wren "
                             "never files system files." % source}
        filed = Path(filed_dir) if filed_dir else \
            Path.home() / "Documents" / "Filed"
        filed.mkdir(parents=True, exist_ok=True)
        slug = _file_slug(source, date)
        pdf_path = filed / ("%s.filed.pdf" % slug)
        txt_path = filed / ("%s.txt" % slug)
        orig_path = filed / ("%s.original%s"
                             % (slug, source.suffix.lower()))
        record_path = filed / ("%s.filing.json" % slug)
        source_hash = _sha256_file(source)
        if not source_hash:
            return {"ok": False,
                    "error": "I could not read %s." % source}
        try:
            _shutil.copyfile(source, orig_path)
        except OSError as e:
            return {"ok": False,
                    "error": "I could not keep the original "
                             "(%s)." % e}
        if _sha256_file(orig_path) != source_hash:
            try:
                orig_path.unlink()
            except OSError:
                pass
            return {"ok": False,
                    "error": "The kept original did not match "
                             "the source, so nothing was filed."}
        try:
            txt_path.write_text(text or "", encoding="utf-8")
        except OSError as e:
            return {"ok": False,
                    "error": "I could not write the text copy "
                             "(%s)." % e}
        title = "%s — %s" % (source.name, ", ".join(tags or [])
                             or "untagged")
        if not _write_searchable_pdf(pdf_path, text or "",
                                     title=title,
                                     keywords=tags or []):
            return {"ok": False,
                    "error": "I could not write the searchable "
                             "PDF — nothing was filed."}
        record = {
            "source": str(source),
            "source_sha256": source_hash,
            "slug": slug,
            "tags": list(tags or []),
            "correspondent": correspondent,
            "date": date,
            "numbers": numbers or [],
            "filed_at": datetime.now(timezone.utc).isoformat(
                timespec="seconds"),
            "files": {"pdf": str(pdf_path), "text": str(txt_path),
                      "original": str(orig_path)},
            "note": ("Filed locally by Wren scan-and-file. "
                     "Never uploaded anywhere."),
        }
        if record_extra:
            record.update(record_extra)
        try:
            record_path.write_text(
                json.dumps(record, indent=2), encoding="utf-8")
        except OSError as e:
            return {"ok": False,
                    "error": "I could not write the filing "
                             "record (%s)." % e}
        return {"ok": True, "slug": slug, "pdf": str(pdf_path),
                "text": str(txt_path),
                "original": str(orig_path),
                "record": str(record_path), "record_data": record}
    except Exception as e:
        return {"ok": False,
                "error": "Filing failed (%s)."
                         % e.__class__.__name__}


# -- confirmation flow ------------------------------------------

def _pending_dir(pending_dir=None):
    return Path(pending_dir) if pending_dir else \
        SELF_DIR / "scan_pending"


def _preview_id(source_path):
    """A stable id for one scan: the source path + size +
    mtime, hashed. The same file scanned twice is the same
    preview; a changed file is a new one."""
    try:
        stat = Path(source_path).stat()
        key = "%s|%d|%r" % (Path(source_path).resolve(),
                            stat.st_size, stat.st_mtime)
    except OSError:
        key = str(source_path)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def preview_scan(path, switches=None, switches_path=None,
                 pending_dir=None, filed_dir=None):
    """Read one paper and prepare it for filing — but file
    nothing. Returns the preview dict, saved under the
    pending dir, with its confirmation text: the tags, the
    correspondent and date, and every number with its
    confidence, so the owner can check it before saying yes.
    Images go through OCR with per-word confidence; other
    files go through the library extractors (a text layer —
    exact characters, still shown back). Returns
    {"ok": False, "error": reason} when the switch is off,
    the file cannot be read, or there is
    no text in it."""
    ok, reason = _scan_allowed(switches, switches_path)
    if not ok:
        return {"ok": False, "error": reason}
    try:
        source = Path(path)
        if not source.is_file():
            return {"ok": False,
                    "error": "I could not find that file: %s"
                             % path}
        if is_system_path(source):
            return {"ok": False,
                    "error": "%s is in a system folder — Wren "
                             "never files system files." % source}
        suffix = source.suffix.lower()
        words = None
        reader = ""
        if suffix in IMAGE_EXTS:
            from tools import vision as visionmod
            result = visionmod.ocr_words(source)
            if not result.get("ok"):
                return {"ok": False,
                        "error": result.get("error", "")}
            words = result["words"]
            text = _words_text(words)
            reader = "tesseract-ocr"
        elif suffix in SUPPORTED_EXTS:
            text, _spans, converter, status, why = extract_text(
                source)
            if status != "indexed":
                return {"ok": False, "error": why}
            reader = converter
        else:
            return {"ok": False,
                    "error": "I cannot read that kind of file "
                             "yet (%s) — a scan image, PDF, or "
                             "text file is what filing reads."
                             % (suffix or "no extension")}
        if len((text or "").strip()) < MIN_TEXT_CHARS:
            return {"ok": False,
                    "error": "I could not read enough text in "
                             "that paper to file it."}
        tagged = tag_document(text, source.name)
        numbers = extract_numbers(
            text, ocr_words=words)
        preview_id = _preview_id(source)
        preview = {
            "ok": True,
            "preview_id": preview_id,
            "source": str(source),
            "source_sha256": _sha256_file(source),
            "reader": reader,
            "text": text,
            "tags": tagged["tags"],
            "evidence": tagged["evidence"],
            "correspondent": tagged["correspondent"],
            "date": tagged["date"],
            "untagged_reason": tagged["untagged_reason"],
            "numbers": numbers,
            "filed_dir": str(Path(filed_dir) if filed_dir
                             else Path.home() / "Documents"
                             / "Filed"),
        }
        preview["confirmation_text"] = confirmation_text(preview)
        try:
            pending = _pending_dir(pending_dir)
            pending.mkdir(parents=True, exist_ok=True)
            (pending / ("%s.json" % preview_id)).write_text(
                json.dumps(preview, indent=2), encoding="utf-8")
        except OSError as e:
            return {"ok": False,
                    "error": "I could not save the preview "
                             "(%s) — nothing was filed." % e}
        return preview
    except Exception as e:
        return {"ok": False,
                "error": "Reading that paper failed (%s)."
                         % e.__class__.__name__}


def confirmation_text(preview):
    """The plain words shown back before anything is filed:
    what kind of paper it looks like, who it is from, its
    date, and every number with its confidence — a
    low-confidence number spelled out and flagged. Always
    ends by asking: nothing is filed until the owner says
    yes."""
    lines = ["I read this paper — %s — as:"
             % (Path(preview.get("source", "")).name or "paper")]
    tags = preview.get("tags") or []
    if tags:
        bits = []
        for tag in tags:
            evidence = (preview.get("evidence") or {}).get(tag)
            if evidence:
                bits.append("%s (matched %s)"
                            % (tag, ", ".join(
                                "%r" % e for e in evidence)))
            else:
                bits.append(tag)
        lines.append("Kind: %s." % "; ".join(bits))
    else:
        lines.append("Kind: %s"
                     % (preview.get("untagged_reason") or
                        "I could not tell what kind of paper "
                        "this is — it stays untagged."))
    if preview.get("correspondent"):
        lines.append("From: %s." % preview["correspondent"])
    date = preview.get("date") or {}
    if date.get("as_written"):
        if date.get("normalized"):
            lines.append("Dated: %s." % date["as_written"])
        else:
            lines.append("Dated: %s (shown as written — I "
                         "cannot tell day from month in that "
                         "form)." % date["as_written"])
    numbers = preview.get("numbers") or []
    if numbers:
        lines.append("Numbers I found — please check each one:")
        for number in numbers:
            lines.append("- %s" % render_number(number))
    else:
        lines.append("I found no amounts, dates or account "
                     "numbers in it.")
    lines.append("Nothing is filed yet. Say yes to file it as "
                 "shown, or correct a number first — for "
                 "example: amount is $42.15.")
    return "\n".join(lines)


def confirm_filing(preview_id, corrections=None,
                   switches=None, switches_path=None,
                   pending_dir=None, filed_dir=None):
    """File a preview the owner has said yes to. corrections
    is {old value: new value} — a number the owner corrected
    is filed with the corrected value and recorded as
    corrected, never silently swapped. Every number shown and
    not corrected is recorded as confirmed as shown. The
    pending preview is deleted once filed. Returns the
    file_paper result, or {"ok": False, "error": reason} when
    the preview is missing or the switch is off. Filing only ever happens through here — never
    straight from a scan."""
    ok, reason = _scan_allowed(switches, switches_path)
    if not ok:
        return {"ok": False, "error": reason}
    try:
        pending = _pending_dir(pending_dir)
        preview_path = pending / ("%s.json" % preview_id)
        try:
            preview = json.loads(
                preview_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"ok": False,
                    "error": "I have no preview %r — scan the "
                             "paper first, then confirm it."
                             % preview_id}
        corrections = corrections or {}
        numbers = []
        for number in preview.get("numbers") or []:
            row = dict(number)
            old = row.get("value", "")
            if old in corrections:
                row["corrected_to"] = corrections[old]
                row["confirmed"] = True
                row["as_shown"] = False
            else:
                row["confirmed"] = True
                row["as_shown"] = True
            numbers.append(row)
        filed = Path(filed_dir) if filed_dir else \
            Path(preview.get("filed_dir") or
                 (Path.home() / "Documents" / "Filed"))
        result = file_paper(
            preview["source"], preview.get("text", ""),
            preview.get("tags") or [],
            filed_dir=filed,
            correspondent=preview.get("correspondent"),
            date=preview.get("date"),
            numbers=numbers,
            record_extra={
                "preview_id": preview_id,
                "reader": preview.get("reader", ""),
                "confirmed_by": "owner",
            })
        if not result.get("ok"):
            return result
        try:
            preview_path.unlink()
        except OSError:
            pass
        return result
    except Exception as e:
        return {"ok": False,
                "error": "Confirming that filing failed (%s)."
                         % e.__class__.__name__}


# -- folders, capture inputs, readers ---------------------------

def _scan_filed_folder_keys(config):
    """(scan_folder, filed_folder) from the library config,
    with the Documents defaults."""
    home = Path.home()
    scan = (config or {}).get("scan_folder") or \
        str(home / "Documents" / "Scans")
    filed = (config or {}).get("filed_folder") or \
        str(home / "Documents" / "Filed")
    return scan, filed


def set_scan_folder(folder, path=None):
    """Point Wren at the folder scans land in. Returns
    (ok, message). A system / home / app folder is refused
    plainly, never set."""
    ok, reason = safe_library_folder(folder)
    if not ok:
        return False, reason
    config = load_config(path)
    config["scan_folder"] = str(Path(folder).expanduser())
    if save_config(config, path):
        return True, ("%s is now the scan folder — put scans "
                      "there and Wren will file them from it."
                      % config["scan_folder"])
    return False, "I could not save the library settings."


def set_filed_folder(folder, path=None):
    """Point Wren at where filed papers live. Returns
    (ok, message)."""
    ok, reason = safe_library_folder(folder)
    if not ok:
        return False, reason
    config = load_config(path)
    config["filed_folder"] = str(Path(folder).expanduser())
    if save_config(config, path):
        return True, ("%s is now where filed papers live."
                      % config["filed_folder"])
    return False, "I could not save the library settings."


def list_scan_folder(config=None):
    """The files waiting in the scan folder: images and
    readable documents, each with its size. A missing folder
    is a plain message, never a crash — and never a silent
    empty list when the folder itself is the problem."""
    config = config or load_config()
    scan, _filed = _scan_filed_folder_keys(config)
    folder = Path(scan).expanduser()
    if not folder.is_dir():
        return {"ok": False, "folder": str(folder),
                "files": [],
                "error": "The scan folder %s does not exist "
                         "yet — create it, or point Wren at "
                         "another folder." % folder}
    files = []
    for entry in sorted(folder.iterdir()):
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        if entry.suffix.lower() in IMAGE_EXTS | SUPPORTED_EXTS:
            try:
                size = entry.stat().st_size
            except OSError:
                size = 0
            files.append({"name": entry.name,
                          "path": str(entry), "size": size})
    return {"ok": True, "folder": str(folder), "files": files,
            "error": ""}


def list_filed(filed_dir=None, config=None):
    """The filed papers: one row per filing record — slug,
    tags, correspondent, date, and where the copies live.
    The record is the list; a filed folder with no records
    is empty, never an error."""
    if filed_dir is None:
        config = config or load_config()
        _scan, filed_dir = _scan_filed_folder_keys(config)
    folder = Path(filed_dir).expanduser()
    rows = []
    if folder.is_dir():
        for record_path in sorted(
                folder.glob("*.filing.json")):
            try:
                data = json.loads(
                    record_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            rows.append({
                "slug": data.get("slug", record_path.stem),
                "tags": data.get("tags") or [],
                "correspondent": data.get("correspondent"),
                "date": (data.get("date") or {}).get(
                    "as_written"),
                "pdf": (data.get("files") or {}).get("pdf", ""),
                "text": (data.get("files") or {}).get("text", ""),
                "original": (data.get("files") or {}).get(
                    "original", ""),
                "filed_at": data.get("filed_at", ""),
            })
    return {"ok": True, "folder": str(folder), "filed": rows}


def capture_sources():
    """Camera and flatbed capture, honestly: neither is built
    on this PC. A scan to a file in the scan folder is the
    path that works today; camera capture on the phone and
    flatbed capture on the PC are device work, not proven
    here — this function names them as unproven inputs
    instead of pretending a capture path works."""
    return {
        "camera": {
            "available": False,
            "reason": ("Camera capture is not built yet — take "
                       "the picture on the phone and put the "
                       "file in the scan folder instead. Phone "
                       "camera capture is device work, not "
                       "proven here."),
        },
        "flatbed": {
            "available": False,
            "reason": ("Flatbed scanner capture is not built "
                       "yet — scan to a file on the PC and put "
                       "it in the scan folder instead. Flatbed "
                       "capture is device work, not proven "
                       "here."),
        },
    }


def available_readers():
    """Which document readers are actually installed on this
    machine. Docling and MarkItDown are one-time installs,
    never bundled; when they are absent this says so
    plainly."""
    readers = {}
    for name, module in (("pypdf", "pypdf"),
                         ("markitdown", "markitdown"),
                         ("docling", "docling")):
        try:
            __import__(module)
            readers[name] = True
        except Exception:
            readers[name] = False
    readers["pdftotext"] = _shutil.which("pdftotext") is not None
    readers["pdftoppm"] = _shutil.which("pdftoppm") is not None
    readers["tesseract"] = _shutil.which("tesseract") is not None
    return readers


def measure_readers(paths, workdir=None):
    """Measure whichever readers are installed on a test set
    of PDFs: characters each reader pulls out of each file,
    and which reader reads each file best. A missing reader
    is listed as missing, never scored as zero and never
    hidden. Docling is measured here only when it is
    installed — in this sandbox it is not, so the queued-job
    shape (queue_docling_job) is what stands for the device.
    Returns {"files": [...], "readers": {...}}."""
    readers = available_readers()
    workdir = Path(workdir) if workdir else BASE / "self"
    rows = []
    for path in paths:
        path = Path(path)
        counts = {}
        best = None
        best_chars = 0
        if readers["pypdf"]:
            text, _spans = _pdf_via_pypdf(path)
            counts["pypdf"] = len((text or "").strip())
        if readers["markitdown"]:
            text = _via_markitdown(path)
            counts["markitdown"] = len((text or "").strip())
        if readers["pdftotext"]:
            text, _spans = _pdf_via_pdftotext(path)
            counts["pdftotext"] = len((text or "").strip())
        text, _spans = _pdf_stdlib(path)
        counts["stdlib-pdf"] = len((text or "").strip())
        if readers["pdftoppm"] and readers["tesseract"]:
            text, _spans = _pdf_ocr(path, workdir)
            counts["tesseract-ocr"] = len((text or "").strip())
        for name, chars in counts.items():
            if chars > best_chars:
                best = name
                best_chars = chars
        rows.append({"path": str(path), "chars": counts,
                     "best": best, "best_chars": best_chars})
    return {"files": rows, "readers": readers}


def queue_docling_job(path, queue_path=None):
    """Queue a hard PDF for Docling (decision 51: Docling as
    a queued background job, lighter fallback for quick
    reads). The queue is the shape that stands for the
    device: Docling is not installed on this machine, so the
    job waits, honestly recorded, and the lighter converters
    answer quick reads meanwhile. Returns the queued job."""
    queue_path = Path(queue_path) if queue_path else \
        SELF_DIR / "docling_queue.json"
    job = {
        "path": str(path),
        "queued_at": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
        "status": "queued",
        "note": ("Docling is not installed on this machine — "
                 "this job waits for the device, where Docling "
                 "runs as a queued background job. Quick reads "
                 "use the lighter converters meanwhile."),
    }
    try:
        queue_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            jobs = json.loads(
                queue_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            jobs = []
        if not isinstance(jobs, list):
            jobs = []
        jobs.append(job)
        queue_path.write_text(json.dumps(jobs, indent=2),
                              encoding="utf-8")
    except OSError as e:
        job["status"] = "not-queued"
        job["note"] = "I could not save the Docling queue (%s)." % e
    return job


def docling_queue_status(queue_path=None):
    """The Docling queue: jobs waiting for the device, and
    whether Docling is installed here at all."""
    queue_path = Path(queue_path) if queue_path else \
        SELF_DIR / "docling_queue.json"
    try:
        jobs = json.loads(queue_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        jobs = []
    if not isinstance(jobs, list):
        jobs = []
    return {"installed": available_readers()["docling"],
            "jobs": jobs}


__all__ = [
    "scan_library", "search", "ask", "embed_unembedded_chunks",
    "library_status", "extract_text", "chunk_markdown",
    "render_chunk_prefix", "verify_citations",
    "load_config", "save_config", "add_folder", "remove_folder",
    "default_folders", "safe_library_folder", "is_system_path",
    "ask_my_files_enabled", "connect",
    "is_document_question", "handle_chat_turn",
    "CHUNK_TARGET_CHARS", "CHUNK_OVERLAP_CHARS", "RRF_K",
    "MMR_LAMBDA", "ABSTAIN_RRF_FLOOR", "ABSTAIN_COSINE_FLOOR",
    "MAX_FILE_BYTES", "SUPPORTED_EXTS",
    # Stage 2 S6 — Scan-and-file
    "SCAN_TAGS", "tag_document", "extract_numbers",
    "confirmation_text", "preview_scan", "confirm_filing",
    "file_paper", "may_surface_library", "available_readers",
    "measure_readers", "queue_docling_job",
    "docling_queue_status", "capture_sources",
    "set_scan_folder", "set_filed_folder", "list_scan_folder",
    "list_filed",
]
