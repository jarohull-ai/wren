"""Pictures and files in chat (V26, images-live-in-chat): the
Images tab is gone, owner attachments, and the moved doors.
The vision model and the picture model are MOCKED — these
tests prove the WIRING, not the models. A real vision
description on a real machine is device-gated to the owner's
T430.
"""
import json
import sys
from pathlib import Path

# PIL is imported at module top ON PURPOSE (Nov 30): the _png helper
# used to import it lazily inside the function, and three pack runs
# (Nov 28, Nov 30 x2) failed all 8 picture tests with
# "ValueError: unknown file extension: .png" — the lazy import
# resolved to the system Pillow (10.2.0) with its PNG plugin
# unregistered, while the same tests pass standalone. Binding PIL
# here, at collection time, pins the good copy before any test
# code runs; _png also calls Image.init() so the PNG plugin is
# registered for whichever copy is loaded.
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gui import chat as chatmod
from tools import chat_attach as attachmod
from tools import forever_memory as fm


def _switches(**kw):
    sw = {"master": True, "image_gen": True, "vision_vlm": True,
          "vision_builtin": True}
    sw.update(kw)
    return sw


def _png(tmp_path, name="pic.png"):
    p = tmp_path / name
    Image.init()  # register the PNG plugin (see the module-top note)
    Image.new("RGB", (20, 20), "blue").save(str(p))
    return p


def _fake_describe(path, use_vlm, switches):
    return "Colours in the picture: #0000ff.\nThe vision model " \
        "says: a blue square."


# --- classify / read ---------------------------------------------------

def test_classify_image_document_unsupported(tmp_path):
    assert attachmod.classify("a.png") == "image"
    assert attachmod.classify("a.JPG") == "image"
    assert attachmod.classify("a.svg") == "unsupported"
    assert attachmod.classify("a.txt") == "document"
    assert attachmod.classify("a.pdf") == "document"
    assert attachmod.classify("a.docx") == "document"
    assert attachmod.classify("a.zip") == "unsupported"
    assert attachmod.classify("a.mp3") == "unsupported"


def test_read_document_text_file(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("The garden needs watering.\nRoses are red.\n",
                 encoding="utf-8")
    got = attachmod.read_document(str(p))
    assert got["ok"] is True
    assert "garden needs watering" in got["text"]


def test_read_document_unsupported_is_plain(tmp_path):
    p = tmp_path / "song.zip"
    p.write_bytes(b"PK\x03\x04")
    got = attachmod.read_document(str(p))
    assert got["ok"] is False
    assert "can't read" in got["reason"]
    assert "plain text" in got["reason"]


def test_read_document_pdf_via_pdftotext(tmp_path):
    # A minimal uncompressed PDF with a text layer.
    pdf = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
           b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
           b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/"
           b"Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
           b"4 0 obj<</Length 60>>stream\nBT /F1 12 Tf 20 180 Td "
           b"(The garden grows roses.) Tj ET\nendstream endobj\n"
           b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
           b"endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
    p = tmp_path / "note.pdf"
    p.write_bytes(pdf)
    got = attachmod.read_document(str(p))
    assert got["ok"] is True
    assert "garden grows roses" in got["text"]


def test_read_document_docx(tmp_path):
    from docx import Document
    p = tmp_path / "note.docx"
    doc = Document()
    doc.add_paragraph("The garden grows roses.")
    doc.save(str(p))
    got = attachmod.read_document(str(p))
    assert got["ok"] is True
    assert "garden grows roses" in got["text"]


# --- posted pictures -----------------------------------------------------

def test_describe_posted_image_vision_on_and_off(tmp_path):
    p = _png(tmp_path)
    got = attachmod.describe_posted_image(
        str(p), switches=_switches(), describe_fn=_fake_describe)
    assert "blue square" in got["reply"]
    assert got["display_path"] == str(p)
    got = attachmod.describe_posted_image(
        str(p), switches=_switches(vision_vlm=False),
        describe_fn=_fake_describe)
    assert "vision model is off" in got["reply"].lower()
    assert "turn on" in got["reply"].lower()
    assert "blue square" not in got["reply"]
    # The picture itself is still shown inline either way.
    assert got["display_path"] == str(p)


def test_handle_attachment_image_document_unsupported(tmp_path):
    p = _png(tmp_path)
    rec = attachmod.handle_attachment(
        str(p), switches=_switches(), describe_fn=_fake_describe)
    assert rec["kind"] == "image"
    assert "blue square" in rec["reply"]
    assert rec["display_path"] == str(p)
    assert attachmod.last_picture() == str(p)

    txt = tmp_path / "notes.txt"
    txt.write_text("The garden needs watering every day.\n",
                   encoding="utf-8")
    rec = attachmod.handle_attachment(str(txt), switches=_switches())
    assert rec["kind"] == "document"
    assert "I read notes.txt" in rec["reply"]
    assert "garden needs watering" in rec["reply"]
    assert "garden needs watering" in rec["text"]

    zipf = tmp_path / "song.zip"
    zipf.write_bytes(b"PK\x03\x04")
    rec = attachmod.handle_attachment(str(zipf), switches=_switches())
    assert rec["kind"] == "unsupported"
    assert "can't read" in rec["reply"]
    assert "plain text" in rec["reply"]


def test_handle_attachment_failure_never_raises(tmp_path):
    rec = attachmod.handle_attachment(
        str(tmp_path / "missing.png"), switches=_switches(),
        describe_fn=_fake_describe)
    assert rec["kind"] in ("image", "unsupported")
    assert rec["reply"]


# --- attachment context for the brain -------------------------------------

def test_attachment_context_document_and_followup(tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("The garden needs watering every day.\n",
                   encoding="utf-8")
    rec = attachmod.handle_attachment(str(txt), switches=_switches())
    ctx = attachmod.attachment_context(
        attachments=[rec], text="what does this say?")
    assert "garden needs watering" in ctx
    assert "notes.txt" in ctx
    # A follow-up with no new attachment only inherits the
    # file when the turn is plainly about that file.
    ctx = attachmod.attachment_context(
        attachments=None, text="what does this file say?")
    assert "garden needs watering" in ctx
    ctx = attachmod.attachment_context(
        attachments=None, text="what is the weather today?")
    assert ctx == ""


# --- chat doors (the old Images-tab functions) -----------------------------

def test_describe_door_needs_a_picture_in_chat(tmp_path, monkeypatch):
    attachmod._last_picture["path"] = None
    assert attachmod.handle_chat_turn(
        "describe this picture", switches=_switches(),
        base=str(tmp_path)) is not None
    reply = attachmod.handle_chat_turn(
        "describe this picture", switches=_switches(),
        base=str(tmp_path))
    assert "don't have a picture in chat" in reply
    p = _png(tmp_path)
    attachmod.note_picture(str(p))
    reply = attachmod.handle_chat_turn(
        "describe this picture", switches=_switches(),
        base=str(tmp_path), describe_fn=_fake_describe)
    assert "blue square" in reply
    assert attachmod.handle_chat_turn(
        "don't describe this picture", switches=_switches(),
        base=str(tmp_path), describe_fn=_fake_describe) is None
    assert attachmod.handle_chat_turn(
        "hello", switches=_switches(), base=str(tmp_path)) is None


def test_list_and_show_picture_doors(tmp_path):
    proj = tmp_path / "projects" / "demo"
    proj.mkdir(parents=True)
    _png(proj, "cat.png")
    _png(proj, "garden.png")
    reply = attachmod.handle_chat_turn(
        "list pictures please", switches=_switches(),
        base=str(tmp_path))
    assert reply is not None
    assert "cat.png" in reply and "garden.png" in reply
    reply = attachmod.handle_chat_turn(
        "show me cat.png please", switches=_switches(),
        base=str(tmp_path))
    assert reply is not None
    assert reply.startswith("Picture shown: ")
    assert reply.endswith("cat.png")
    assert attachmod.last_picture().endswith("cat.png")
    reply = attachmod.handle_chat_turn(
        "show me missing.png please", switches=_switches(),
        base=str(tmp_path))
    assert reply is not None
    assert "couldn't find" in reply
    reply = attachmod.handle_chat_turn(
        "open this picture please", switches=_switches(),
        base=str(tmp_path))
    assert reply is not None
    assert reply.startswith("Open in viewer: ")
    assert reply.endswith("cat.png")


def test_save_picture_door_and_copy(tmp_path):
    """V36: "save this picture" next to "open this picture"
    — the door returns the marker, and save_picture copies
    the file, de-duplicated, verified by size."""
    attachmod._last_picture["path"] = None
    reply = attachmod.handle_chat_turn(
        "save this picture please", switches=_switches(),
        base=str(tmp_path))
    assert reply is not None
    assert "don't have a picture in chat" in reply
    p = _png(tmp_path)
    attachmod.note_picture(str(p))
    reply = attachmod.handle_chat_turn(
        "save this picture please", switches=_switches(),
        base=str(tmp_path))
    assert reply is not None
    assert reply.startswith("Save this picture: ")
    assert reply.endswith("pic.png")
    assert attachmod.handle_chat_turn(
        "don't save this picture", switches=_switches(),
        base=str(tmp_path)) is None
    # The copy itself: bytes land, a second save to the same
    # folder de-dupes instead of overwriting, and a missing
    # source says so plainly.
    dest_dir = tmp_path / "kept"
    ok, msg = attachmod.save_picture(str(p), dest_dir=dest_dir)
    assert ok is True
    assert "Saved the picture to" in msg
    saved = dest_dir / "pic.png"
    assert saved.is_file()
    assert saved.read_bytes() == p.read_bytes()
    ok, msg = attachmod.save_picture(str(p), dest_dir=dest_dir)
    assert ok is True
    assert (dest_dir / "pic (2).png").is_file()
    ok, msg = attachmod.save_picture(
        str(tmp_path / "gone.png"), dest_dir=dest_dir)
    assert ok is False
    assert "isn't there" in msg
    # A picture in chat is always backed by a saved file:
    # note_picture refuses a path that is not a file.
    attachmod.note_picture(str(tmp_path / "gone.png"))
    assert attachmod.last_picture() == str(p)
    attachmod.note_picture(None)
    assert attachmod.last_picture() == str(p)


def test_show_svg_opens_in_viewer_not_inline(tmp_path):
    proj = tmp_path / "projects" / "demo"
    proj.mkdir(parents=True)
    (proj / "plan.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"></svg>',
        encoding="utf-8")
    reply = attachmod.handle_chat_turn(
        "show me plan.svg please", switches=_switches(),
        base=str(tmp_path))
    assert reply is not None
    assert "system viewer" in reply
    assert reply.startswith("That one is a drawing")


# --- through the real talk paths -----------------------------------------

def _gui_paths(tmp_path):
    sw = tmp_path / "switches.json"
    sw.write_text(json.dumps(
        {"master": True, "image_gen": True, "vision_vlm": True,
         "vision_builtin": True}), encoding="utf-8")
    return {"store": str(tmp_path / "self" / "memories.json"),
            "corrections": str(tmp_path / "self" / "corrections.json"),
            "people": str(tmp_path / "self" / "people.json"),
            "profile": str(tmp_path / "self" / "profile.json"),
            "chat_log": str(tmp_path / "runs" / "chat.jsonl"),
            "switches": str(sw),
            "proactive_state": str(tmp_path / "proactive_state.json")}


def test_describe_door_through_gui_talk_path(tmp_path, monkeypatch):
    from tools import vision as visionmod
    monkeypatch.setattr(visionmod, "describe_picture",
                        lambda path, prompt=None, models_dir=None,
                        use_vlm=True, switches=None:
                        "Colours: #0000ff.\nThe vision model says: "
                        "a blue square.")
    p = _png(tmp_path)
    attachmod.note_picture(str(p))
    result = chatmod.chat_turn(
        "describe this picture please", paths=_gui_paths(tmp_path))
    assert result["ok"] is True
    assert "blue square" in result["reply"]


def test_attachment_context_reaches_the_brain(tmp_path, monkeypatch):
    """A question asked with a file rides in the brain's
    prompt — proven by capturing the prompt, with a canned
    brain standing in for the model."""
    txt = tmp_path / "notes.txt"
    txt.write_text("The garden needs watering every day.\n",
                   encoding="utf-8")
    rec = attachmod.handle_attachment(str(txt), switches=_switches())
    seen = {}

    def _canned(route, prompt, **kw):
        seen["prompt"] = prompt
        return {"ok": True, "text": "Water it daily."}

    monkeypatch.setattr(chatmod.brain, "route",
                        lambda route: {"model": "fake",
                                       "tier": "mid"})
    monkeypatch.setattr(chatmod.brain, "generate", _canned)
    result = chatmod.chat_turn(
        "what does this say?", paths=_gui_paths(tmp_path),
        attachments=[rec])
    assert result["ok"] is True
    assert "garden needs watering" in seen["prompt"]
    assert "notes.txt" in seen["prompt"]
    # An ordinary turn with no attachment never inherits it.
    seen.clear()
    result = chatmod.chat_turn(
        "what is the weather today?", paths=_gui_paths(tmp_path))
    assert "garden needs watering" not in seen.get("prompt", "")


def test_attach_door_through_cli_talk_path(tmp_path):
    import main as mainmod
    proj = tmp_path / "projects" / "demo"
    proj.mkdir(parents=True)
    _png(proj, "cat.png")
    monkeypatch_base = tmp_path
    import unittest.mock as mock
    with mock.patch.object(mainmod, "BASE", monkeypatch_base):
        reply = mainmod._handle_command_turn_inner(
            "list pictures please",
            fm.empty_store(), fm.empty_people(), {}, "2026-11-15",
            {"master": True, "image_gen": True})
    assert reply is not None
    assert "cat.png" in reply


def test_save_door_through_cli_talk_path(tmp_path):
    """V36: the CLI has no picker, so "save this picture"
    saves to saved-pictures/ under the tree and says where.
    Draw it, see it, save it, open the saved file."""
    import main as mainmod
    p = _png(tmp_path, "cat.png")
    attachmod.note_picture(str(p))
    import unittest.mock as mock
    with mock.patch.object(mainmod, "BASE", tmp_path):
        reply = mainmod._handle_command_turn_inner(
            "save this picture please",
            fm.empty_store(), fm.empty_people(), {}, "2026-11-15",
            {"master": True, "image_gen": True})
    assert reply is not None
    assert "Saved the picture to" in reply
    assert "saved-pictures" in reply
    saved = tmp_path / "saved-pictures" / "cat.png"
    assert saved.is_file()
    from PIL import Image
    with Image.open(saved) as img:
        assert img.size == (20, 20)
