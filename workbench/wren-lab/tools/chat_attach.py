"""Pictures and files in chat (V26, images-live-in-chat).

The Images tab is gone: everything it did lives in chat now.
This module is the chat side of that, in three parts:

1. OWNER ATTACHMENTS. The owner posts a picture or a file to
   the chat box and Wren looks at it / reads it. Files posted
   in chat are the owner's own files handed to Wren — they are
   read on this PC only, never uploaded anywhere, never sent
   anywhere, never added to any library unless the owner asks.
   - A picture is described by the EXISTING vision model
     (tools/vision.py describe_picture). If the vision model
     or its switch (vision_vlm) is off, Wren says so plainly
     and offers to turn it on — no description at all, not
     even a half one volunteered unasked.
   - A document is read by the EXISTING document reader
     (tools/document_library.py extract_text). The honest
     list of what can be read is READABLE_EXTS below; anything
     else gets a plain "I can't read that" — never a fake
     answer. A file that is too big, empty, or unreadable
     says so plainly too.
   - A failed picture/file read never breaks the chat turn:
     it says so plainly and carries on with words.

2. CHAT DOORS for the old Images-tab functions, so nothing
   it did is lost: "list pictures" (the project pictures
   list), "show me <picture>" (inline in chat), "describe
   this picture" (the old "Describe this picture" button —
   built-in colours/OCR plus the vision model when its switch
   is on), "open this picture" (the old "Open in system
   viewer" button), "save this picture" (V36: copy the
   picture in chat to a folder the person picks — every
   picture shown in chat is backed by a saved file, so
   there is always something to save). Camera looks are NOT
   part of this: they never lived on the Images tab — they
   feed the senses stream from the seeing loop, and are
   untouched.

3. The picture registry: the last picture shown in chat
   (posted, drawn, or shown from a project) and the last
   attachment, kept in memory for this session only, so
   "describe this picture" and "what does that file say"
   have something to point at. The registry never leaves
   the process and never writes a file.

This module decides and reads; it never draws a picture
itself (that is tools/image_gen.py) and never shows one
itself (that is gui/app.py _append_chat_image). The App
turns the markers in a reply ("Picture shown: <path>",
"Open in viewer: <path>") into the on-screen picture or
the system viewer — the same marker pattern the picture
door already uses ("Picture saved to <path>").

Stdlib + the existing vision/document modules only. Never
raises.
"""

import json
import re
import shutil
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# Pictures Wren can show inline in chat (PIL-readable raster
# images). SVG drawings are NOT inline pictures: they are
# vector drawings, and this PC has no SVG rasterizer — they
# open in the system viewer instead, said plainly.
IMAGE_EXTS = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"})

# Documents Wren can read, via tools/document_library.py
# extract_text (tiered converters: plain text direct, PDF via
# pdftotext/stdlib/OCR, DOCX via python-docx/stdlib, XLSX/PPTX
# via the stdlib readers, HTML/EPUB the same way). Anything
# not on this list is honestly "I can't read that".
READABLE_EXTS = frozenset(
    {".txt", ".md", ".markdown", ".csv", ".pdf", ".docx",
     ".xlsx", ".pptx", ".html", ".htm", ".epub"})

# A file too big to put in a chat turn whole: the first
# 8,000 characters go in as context, and the reply says so.
CONTEXT_CHARS = 8000
# The excerpt shown when a file is posted with no question.
EXCERPT_CHARS = 600

READABLE_LIST = ("plain text (.txt, .md, .csv), PDF, Word "
                 "(.docx), spreadsheet (.xlsx), slides (.pptx), "
                 "web page (.html), and book (.epub) files")

_last_picture = {"path": None}
_last_attachment = {"record": None}


def _tree_base(base=None):
    return Path(base) if base else BASE


def classify(path):
    """What a posted file is: "image", "document", or
    "unsupported". Never raises."""
    try:
        suffix = Path(path).suffix.lower()
    except Exception:
        return "unsupported"
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in READABLE_EXTS:
        return "document"
    return "unsupported"


def note_picture(path):
    """This picture is the one in chat now (posted, drawn, or
    shown). Only a real saved file is ever recorded (V36):
    a picture in chat is always backed by a file on disk —
    never show-only, never a picture that exists only on
    screen and is gone when the chat scrolls — so a path
    that is not a file is refused and the last real one
    stays. Never raises."""
    try:
        if path and Path(path).is_file():
            _last_picture["path"] = str(path)
    except Exception:
        pass


def save_picture(src, dest_path=None, dest_dir=None):
    """Copy the picture in chat to somewhere the owner can
    keep it (V36, "save this picture"). One of dest_path
    (the exact file, from a picker) or dest_dir (a folder —
    the plain file name, de-duplicated when it is already
    there) must be given. The copy is verified by size
    after; a missing source, a same-file copy, or a failed
    copy says so plainly. Returns (ok, message). Never
    raises."""
    try:
        if not src or not Path(src).is_file():
            return (False,
                    "I couldn't save that picture — the file "
                    "isn't there: %s" % src)
        if dest_path:
            # An exact file, chosen in a picker — the picker
            # already asked about replacing it, so the choice
            # stands.
            dest = Path(dest_path)
        elif dest_dir:
            dest = Path(dest_dir) / Path(src).name
            if dest.exists():
                stem = dest.stem
                suffix = dest.suffix
                n = 2
                while True:
                    cand = dest.parent / (
                        "%s (%d)%s" % (stem, n, suffix))
                    if not cand.exists():
                        dest = cand
                        break
                    n += 1
        else:
            return (False,
                    "I couldn't save that picture — I wasn't "
                    "told where to put it.")
        try:
            if Path(src).resolve() == dest.resolve():
                return (True,
                        "That picture is already saved there: "
                        "%s" % dest)
        except Exception:
            pass
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        try:
            shutil.copy2(str(src), str(dest))
        except Exception as exc:
            return (False,
                    "I couldn't save that picture (%s) — "
                    "nothing was copied." % exc.__class__.__name__)
        try:
            if not dest.is_file() \
                    or dest.stat().st_size != Path(src).stat().st_size:
                return (False,
                        "I couldn't save that picture — the copy "
                        "didn't come out right, so I left the "
                        "original alone.")
        except Exception:
            return (False,
                    "I couldn't save that picture — I couldn't "
                    "check the copy, so I won't say it worked.")
        return (True, "Saved the picture to %s." % dest)
    except Exception as exc:
        return (False,
                "I couldn't save that picture (%s)."
                % exc.__class__.__name__)


def last_picture():
    """The last picture shown in chat, or None. Never raises."""
    try:
        return _last_picture.get("path")
    except Exception:
        return None


def note_attachment(record):
    """Remember the last attachment for this session (in
    memory only — nothing is written to disk). Never raises."""
    try:
        _last_attachment["record"] = dict(record) if record else None
    except Exception:
        pass


def last_attachment():
    """The last attachment record, or None. Never raises."""
    try:
        rec = _last_attachment.get("record")
        return dict(rec) if rec else None
    except Exception:
        return None


def _switches(switches=None, base=None):
    """The switches dict: the caller's, or the tree's file.
    Never raises."""
    if switches is not None:
        return dict(switches)
    try:
        data = json.loads((_tree_base(base) / "self"
                           / "switches.json").read_text(
                               encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def describe_posted_image(path, switches=None, base=None,
                          describe_fn=None):
    """Describe a picture the owner just posted, with the
    vision model. Returns {"reply", "display_path"}:
    display_path is the picture itself (it is shown inline
    in chat either way — showing it is not describing it).
    With the vision model switch (vision_vlm) off, the reply
    is a plain refusal plus the offer to turn it on — NO
    description, not even colours/OCR volunteered unasked.
    ``describe_fn`` is a test hook only (a callable taking
    (path, use_vlm, switches) -> text); production passes
    none and gets the real vision describe. Never raises."""
    try:
        path = str(path)
        if not Path(path).is_file():
            return {"reply": ("There is no file at %s — nothing "
                              "to describe." % path),
                    "display_path": None}
        sw = _switches(switches, base)
        if not sw.get("vision_vlm"):
            return {"reply": (
                "The vision model is off, so I can't describe "
                "pictures yet. Say 'turn on the vision model' "
                "and I'll look at it."),
                "display_path": path}
        if describe_fn is not None:
            text = describe_fn(path, True, sw)
        else:
            from tools import vision as visionmod
            text = visionmod.describe_picture(
                path, use_vlm=True, switches=sw)
        text = (text or "").strip()
        if not text:
            return {"reply": (
                "I could not describe that picture — the vision "
                "model gave me nothing to say about it."),
                "display_path": path}
        return {"reply": text, "display_path": path}
    except Exception as exc:
        return {"reply": ("I could not describe that picture "
                          "(%s)." % exc.__class__.__name__),
                "display_path": str(path)}


def describe_picture_in_chat(path, switches=None, base=None,
                             describe_fn=None):
    """The old Images-tab "Describe this picture" button, in
    chat: built-in colours/OCR plus the vision model when its
    switch is on — exactly what the button did. With the
    vision model off, the built-in half still answers, and a
    plain line says the vision model is off and offers to
    turn it on. ``describe_fn`` is a test hook only.
    Never raises."""
    try:
        path = str(path)
        sw = _switches(switches, base)
        if describe_fn is not None:
            text = describe_fn(path, bool(sw.get("vision_vlm")), sw)
        else:
            from tools import vision as visionmod
            text = visionmod.describe_picture(
                path, use_vlm=bool(sw.get("vision_vlm")), switches=sw)
        text = (text or "").strip()
        if not text:
            return "I could not describe that picture."
        if not sw.get("vision_vlm"):
            text += ("\nThe vision model is off — turn it on for "
                     "a fuller description.")
        return text
    except Exception as exc:
        return ("I could not describe that picture "
                "(%s)." % exc.__class__.__name__)


def read_document(path, base=None, extract_fn=None):
    """Read a posted document's text. Returns {"ok", "text",
    "reason"} — text is the whole extracted text (the caller
    trims it for context), reason is the plain why when it
    could not be read. ``extract_fn`` is a test hook only.
    Never raises."""
    try:
        p = Path(path)
        if not p.is_file():
            return {"ok": False, "text": "",
                    "reason": "There is no file at %s." % path}
        suffix = p.suffix.lower()
        if suffix not in READABLE_EXTS:
            return {"ok": False, "text": "",
                    "reason": ("I can't read %s files — I can read "
                               "%s." % (suffix or "that kind",
                                        READABLE_LIST))}
        if extract_fn is not None:
            text, _spans, _conv, status, reason = extract_fn(path)
        else:
            from tools import document_library as libmod
            text, _spans, _conv, status, reason = \
                libmod.extract_text(path)
        if status != "indexed" or not (text or "").strip():
            why = (reason or "").strip()
            return {"ok": False, "text": "",
                    "reason": ("I could not read %s (%s)."
                               % (p.name, why or "no text in it"))}
        return {"ok": True, "text": text, "reason": ""}
    except Exception as exc:
        return {"ok": False, "text": "",
                "reason": ("I could not read that file "
                           "(%s)." % exc.__class__.__name__)}


def handle_attachment(path, question=None, switches=None,
                      base=None, describe_fn=None, extract_fn=None):
    """One posted file: look at it / read it, and answer.
    Returns {"kind", "name", "reply", "display_path",
    "text", "description"}:
    - kind "image": the picture is shown inline (display_path)
      and described (or the plain refusal when the vision
      model is off); description carries the vision text for
      a question about it.
    - kind "document": text carries the extracted text; the
      reply is a read summary with an excerpt when there is
      no question (a question is answered by the caller, with
      the text as context — see attachment_context).
    - kind "unsupported": the reply is the plain refusal plus
      the honest list; text and display_path are None.
    A question does not change the reply here: the caller
    runs the brain turn with this record as context and shows
    that reply instead. Never raises."""
    try:
        p = Path(path)
        name = p.name
        kind = classify(path)
        if kind == "image":
            note_picture(str(p))
            got = describe_posted_image(
                str(p), switches=switches, base=base,
                describe_fn=describe_fn)
            record = {"kind": "image", "name": name,
                      "path": str(p), "reply": got["reply"],
                      "display_path": got["display_path"],
                      "text": "", "description": got["reply"]}
            note_attachment(record)
            return record
        if kind == "document":
            got = read_document(str(p), base=base,
                                extract_fn=extract_fn)
            if not got["ok"]:
                record = {"kind": "unsupported", "name": name,
                          "path": str(p), "reply": got["reason"],
                          "display_path": None, "text": None,
                          "description": ""}
                note_attachment(record)
                return record
            text = got["text"]
            words = len(text.split())
            excerpt = text.strip()[:EXCERPT_CHARS]
            reply = ("I read %s — about %d words. It starts: %s"
                     % (name, words, excerpt))
            if len(text) > EXCERPT_CHARS:
                reply += " […]"
            record = {"kind": "document", "name": name,
                      "path": str(p), "reply": reply,
                      "display_path": None, "text": text,
                      "description": ""}
            note_attachment(record)
            return record
        record = {"kind": "unsupported", "name": name,
                  "path": str(p),
                  "reply": ("I can't read %s files — I can read "
                            "%s." % (p.suffix.lower()
                                    or "that kind", READABLE_LIST)),
                  "display_path": None, "text": None,
                  "description": ""}
        note_attachment(record)
        return record
    except Exception as exc:
        return {"kind": "unsupported", "name": str(path),
                "path": str(path),
                "reply": ("I could not take that file "
                          "(%s)." % exc.__class__.__name__),
                "display_path": None, "text": None,
                "description": ""}


def attachment_context(attachments=None, text=None):
    """The context block for a brain turn about an attachment:
    the attached picture's description, or the attached
    document's text (trimmed), or — for a follow-up turn with
    no new attachment — the last attachment's text, but ONLY
    when the turn is plainly about that file ("this file",
    "that file", "what does it say", "does it mention"). An
    ordinary turn never inherits a file's content. Returns ""
    when there is nothing to add. Never raises."""
    try:
        records = list(attachments or [])
        if not records:
            rec = last_attachment()
            if not rec:
                return ""
            low = (text or "").lower()
            about_file = any(
                phrase in low for phrase in (
                    "this file", "that file", "the file",
                    "the document", "what does it say",
                    "does it say", "does it mention",
                    "in the file", "in that file",
                    "what's in it", "what is in it"))
            if not about_file:
                return ""
            records = [rec]
        blocks = []
        for rec in records:
            rec = rec or {}
            kind = rec.get("kind")
            name = rec.get("name") or "the attached file"
            if kind == "image" and rec.get("description"):
                blocks.append(
                    "The owner attached a picture called %s. "
                    "What the vision model said about it: %s"
                    % (name, rec["description"]))
            elif kind == "document" and rec.get("text"):
                content = (rec["text"] or "").strip()
                trimmed = ""
                if len(content) > CONTEXT_CHARS:
                    content = content[:CONTEXT_CHARS]
                    trimmed = " (trimmed — the file is longer)"
                blocks.append(
                    "The owner attached a file called %s. Its "
                    "contents%s:\n%s" % (name, trimmed, content))
        return "\n\n".join(blocks)
    except Exception:
        return ""


# --- chat doors (the old Images-tab functions, in chat) ----------

def _list_pictures(base=None):
    try:
        from gui import project_store as pstore
        root = _tree_base(base) / "projects"
        paths = pstore.list_images(root)
    except Exception:
        return None
    if not paths:
        return ("There are no pictures under projects/ yet — "
                "draw one, or post one in chat.")
    names = [Path(p).name for p in paths]
    return ("Pictures under projects/:\n"
            + "\n".join("- %s" % n for n in names)
            + "\nSay 'show me <name>' to see one in chat.")


def _find_project_picture(name, base=None):
    """A project picture by file name (exact, then a unique
    partial match). Returns the path string, or None. Never
    raises."""
    try:
        from gui import project_store as pstore
        root = _tree_base(base) / "projects"
        paths = pstore.list_images(root)
        low = (name or "").strip().lower()
        for p in paths:
            if Path(p).name.lower() == low:
                return p
        matches = [p for p in paths
                   if low and low in Path(p).name.lower()]
        if len(matches) == 1:
            return matches[0]
        return None
    except Exception:
        return None


def handle_chat_turn(text, switches=None, base=None,
                     describe_fn=None):
    """Chat doors for pictures in chat. Returns the reply
    string, or None when the turn is not one. The App turns
    the markers into the on-screen picture, the system
    viewer, or the save picker: "Picture shown: <path>"
    (inline in chat), "Open in viewer: <path>" (the system
    viewer), "Save this picture: <path>" (V36 — the App
    asks where it goes; the CLI saves it to saved-pictures/
    and says where). Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        # "list pictures" / "what pictures are there".
        m = re.search(
            r"\b(?:list|show me|what|which)\b.{0,30}?\bpictures\b",
            low)
        if m and "thinking" not in low \
                and not _pm.negated_before(stripped, m.start()):
            listed = _list_pictures(base)
            if listed is not None:
                return listed
        # "describe this picture" / "what is in this picture".
        m = re.search(
            r"\b(?:describe|what'?s in|what is in|tell me about)"
            r"\b.{0,20}?\b(?:this|the|that)\s+picture\b", low)
        if m and not _pm.negated_before(stripped, m.start()):
            path = last_picture()
            if not path:
                return ("I don't have a picture in chat right "
                        "now — post one, or ask me to draw one, "
                        "and I'll describe it.")
            return describe_picture_in_chat(
                path, switches=switches, base=base,
                describe_fn=describe_fn)
        # "show me <name>" — a project picture, inline in chat.
        m = re.search(
            r"\bshow\s+(?:me\s+)?(?:the\s+)?(.+?\.(?:png|jpg|"
            r"jpeg|gif|bmp|webp|svg))\b", low)
        if m and not _pm.negated_before(stripped, m.start()):
            name = m.group(1).strip()
            found = _find_project_picture(name, base)
            if found is None:
                return ("I couldn't find a picture called %r "
                        "under projects/ — say 'list pictures' "
                        "to see what's there." % name)
            if Path(found).suffix.lower() == ".svg":
                return ("That one is a drawing (%s) — drawings "
                        "open in the system viewer, not in chat. "
                        "Open in viewer: %s"
                        % (Path(found).name, found))
            note_picture(found)
            return "Picture shown: %s" % found
        # "open this picture" / "open this drawing".
        m = re.search(
            r"\bopen\b.{0,20}?\bthis\s+(?:picture|drawing|image)\b",
            low)
        if m and not _pm.negated_before(stripped, m.start()):
            path = last_picture()
            if not path:
                return ("I don't have a picture in chat right "
                        "now — post one, or ask me to draw one.")
            return "Open in viewer: %s" % path
        # "save this picture" / "save that picture" (V36) —
        # next to "open this picture": the picture in chat,
        # copied to a folder the person picks (GUI) or to
        # saved-pictures/ (CLI). The marker carries the
        # source; the caller does the saving.
        m = re.search(
            r"\bsave\b.{0,20}?\b(?:this|that|the)\s+"
            r"(?:picture|drawing|image)\b",
            low)
        if m and not _pm.negated_before(stripped, m.start()):
            path = last_picture()
            if not path:
                return ("I don't have a picture in chat right "
                        "now — post one, or ask me to draw one, "
                        "and I'll save it.")
            return "Save this picture: %s" % path
        return None
    except Exception:
        return None
