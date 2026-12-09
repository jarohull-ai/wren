"""Saved pictures Wren wants to remember (V40.10).

Bunny, Dec 7 ~22:37 CST: Wren should be able to save pictures of
stuff on the screen or that the camera sees, to remember things it
wants to remember — and LABEL them, so it remembers WHY it took them
and WHAT info it wanted from them.

The shape:
- Storage: ``self/pictures/`` (the image files) + ``self/pictures.json``
  (the registry — the source of truth). One registry entry per picture:
  the file, the source (screen / camera), the label (why + info
  wanted), when, how often it was looked at, whether the owner said
  to keep it, and whether the file was deleted.
- The label is the searchable part (text). Wren finds a picture by its
  label, then looks at the picture again (vision) only when it needs
  the detail. The label is the summary; the picture is the detail.
  Pictures never enter the talk prompt — only a 1-line fact when one
  is relevant.
- Save: a screen screenshot (``screen_watch.capture_screenshot``) or
  a camera photo (``looker.capture_once``), at the moment of the save
  decision. The seeing loop keeps only a text description and a frame
  hash, never a file — so a saved picture is "what is on the screen
  (or camera) NOW", labelled with what Wren wanted to remember. For
  an owner-asked save that is exactly right (they are looking at it
  now); for a Wren-initiated save the label carries the sight it was
  about.
- Delete (Bunny, Dec 7 ~22:38 CST): when Wren runs out of room, or
  decides it doesn't want to remember something anymore, it deletes
  it — least important first, never the core things. The picture FILE
  goes; the MEMORY stays: the label, what it was, why it mattered, and
  why it was deleted are archived as a forever-memory row (kind
  "episodic", source "self-action"), so Wren still knows it had the
  picture and what it was about. Every deletion is recorded in the
  action ledger and announced plainly — nothing solo happens silently.
  The owner can always override: "don't delete that one" (keep) or
  delete a picture herself.
- "Never stores raw screenshots" (continuous screen watching) STAYS.
  This feature is DELIBERATE, chosen saves only — one picture, one
  moment, because Wren (or the owner) decided it is worth remembering.
  It never records continuously.

Switch: ``save_pictures`` (default OFF, owner-only). Master OFF refuses
everything; ``screen`` / ``camera`` OFF refuse that source. The switch
is on the CAN list when on and absent when off, enforced in code
(``_gate``) as well as in the prompt list.

Stdlib only, plus the existing capture/describe primitives. Never
raises: a failed capture, a missing file, or a corrupt registry is a
plain refusal or an empty list, never an exception into the caller.
``capture_fn`` / ``describe_fn`` are test hooks only.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PICTURES_DIR_NAME = "pictures"
REGISTRY_NAME = "pictures.json"
AUTO_SAVE_MIN_GAP_SECONDS = 30 * 60  # at most one Wren-initiated save per 30 min

# --- Storage -------------------------------------------------------------


def pictures_dir(base=None):
    """Where saved pictures live."""
    try:
        root = Path(base) if base else BASE
    except Exception:
        root = BASE
    return root / "self" / PICTURES_DIR_NAME


def registry_path(base=None):
    """Path of the pictures registry."""
    try:
        root = Path(base) if base else BASE
    except Exception:
        root = BASE
    return root / "self" / REGISTRY_NAME


def load_registry(base=None):
    """All registry entries, oldest first. Corrupt/missing reads as []."""
    try:
        path = registry_path(base)
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        return [row for row in data
                if isinstance(row, dict) and row.get("file")]
    except Exception:
        return []


def _save_registry(base, entries):
    """Atomic write (tmp + replace). Returns True on success."""
    try:
        path = registry_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, indent=2),
                       encoding="utf-8")
        tmp.replace(path)
        return True
    except Exception:
        return False


# --- Switches and the gate -----------------------------------------------


def _switches(switches=None, base=None):
    """The live switch dict (given, or loaded). Never raises."""
    if isinstance(switches, dict):
        return switches
    try:
        from tools import steps_engine as _se
        return _se.load_switches() or {}
    except Exception:
        return {}


def _gate(source, switches):
    """Can a picture from ``source`` ("screen"/"camera") be saved?
    Returns (ok, reason). Master OFF, save_pictures OFF, or the
    source switch OFF all refuse plainly. Never raises."""
    try:
        sw = switches or {}
        if not sw.get("master", True):
            return False, ("The Master switch is OFF — nothing runs. "
                           "Turn the Master switch on in the Switches tab.")
        if not sw.get("save_pictures", False):
            return False, ("The save-pictures switch is OFF — turn it on "
                           "in the Switches tab to let me save pictures I "
                           "want to remember.")
        if source == "screen" and not sw.get("screen", False):
            return False, ("The screen switch is OFF — turn it on to let "
                           "me save a picture of the screen.")
        if source == "camera" and not sw.get("camera", False):
            return False, ("The camera switch is OFF — turn it on to let "
                           "me save a picture from the camera.")
        return True, ""
    except Exception:
        return False, "I could not check the switches."


# --- Capture (default: the existing primitives) ---------------------------


def _default_capture(source, path):
    """Grab the screen (or one camera frame) to ``path``.
    Returns (ok, error). Never raises."""
    try:
        if source == "camera":
            from tools import looker as _looker
            return _looker.capture_once(str(path))
        from tools import screen_watch as _sw
        _saved, error = _sw.capture_screenshot(str(path))
        if _saved:
            return True, ""
        return False, error or "I could not capture the screen."
    except Exception as exc:
        return False, "The capture failed (%s)." % exc.__class__.__name__


# --- Save ----------------------------------------------------------------


def _next_filename(directory, at):
    """A unique picture filename: pic-YYYYMMDD-HHMMSS-<n>.png."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(at))
    n = 0
    while True:
        name = "pic-%s-%d.png" % (stamp, n) if n else "pic-%s.png" % stamp
        if not (directory / name).exists():
            return name
        n += 1


def _clean_label_text(text):
    """Strip a reasoning model's <think> markup from a label or
    info string before it is stored. The brain's private thinking
    is never part of what Wren remembers — a stored label must be
    clean words, so it never leaks into a find, a look-again, a
    delete announcement, or the forever memory. Falls back to a
    local regex when say_it cannot be imported. Never raises."""
    try:
        from tools import say_it as _say
        return _say.strip_reasoning_tags(text)
    except Exception:
        pass
    try:
        text = str(text or "")
        text = re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>",
                      "", text, flags=re.I | re.S)
        text = re.sub(r"<think(?:ing)?>.*$", "", text, flags=re.I | re.S)
        text = re.sub(r"</think(?:ing)?>", "", text, flags=re.I)
        return text.strip()
    except Exception:
        return ""


def save_picture(source, label, info_wanted, switches=None, base=None,
                 capture_fn=None, at=None, by_owner=False):
    """Save one picture Wren (or the owner) decided is worth
    remembering. ``source`` is "screen" or "camera"; ``label`` is WHY
    it was taken, ``info_wanted`` is WHAT info was wanted from it.
    Returns (ok, message, entry-or-None). The message is plain words
    for the owner; the entry is the registry row. Never raises."""
    try:
        source = (source or "").strip().lower()
        if source not in ("screen", "camera"):
            return False, "I can only save a picture from the screen or the camera.", None
        sw = _switches(switches, base)
        ok, reason = _gate(source, sw)
        if not ok:
            return False, reason, None
        label = " ".join(_clean_label_text(label).split())[:200]
        info_wanted = " ".join(_clean_label_text(info_wanted).split())[:200]
        if not label:
            label = ("what was on the screen" if source == "screen"
                     else "what the camera saw")
        at = at if at is not None else time.time()
        directory = pictures_dir(base)
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except Exception:
            return False, "I could not make a place to save pictures.", None
        filename = _next_filename(directory, at)
        target = directory / filename
        capture = capture_fn or _default_capture
        try:
            captured, error = capture(source, str(target))
        except Exception as exc:
            captured, error = False, "The capture failed (%s)." % exc.__class__.__name__
        if not captured:
            return False, (error or "I could not take that picture."), None
        entries = load_registry(base)
        next_id = 1
        for row in entries:
            try:
                next_id = max(next_id, int(row.get("id") or 0) + 1)
            except Exception:
                pass
        entry = {
            "id": next_id,
            "file": filename,
            "source": source,
            "label": label,
            "info_wanted": info_wanted,
            "at": at,
            "views": 0,
            "keep": False,
            "deleted": False,
            "deleted_at": None,
            "deleted_reason": "",
            "importance": 40,
        }
        entries.append(entry)
        _save_registry(base, entries)
        try:
            from tools import action_ledger as _ledger
            _ledger.record(
                base, action="save_picture",
                canonical="save a picture of the %s" % source,
                did="Saved a picture of %s (%s)" % (label, source),
                for_whom="owner", context="", source="asked" if by_owner else "own",
                outcome="ok", at=at)
        except Exception:
            pass
        return True, "Saved a picture of %s." % label, entry
    except Exception:
        return False, "I could not save that picture.", None


# --- Find / list / look again --------------------------------------------


def _content_words(text):
    """Lowercased content words (no tiny stopwords)."""
    stop = {"a", "an", "the", "of", "to", "is", "it", "on", "in",
            "and", "for", "my", "me", "that", "this", "what", "was"}
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if w not in stop]


def _find_entry(entries, ref):
    """The entry ``ref`` names — an id (int or digit string) or a
    label substring (most recent match wins). None when no match.
    Only live (not deleted) entries are found."""
    try:
        live = [row for row in entries if not row.get("deleted")]
        if ref is None:
            return None
        if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
            want = int(ref)
            for row in live:
                if int(row.get("id") or 0) == want:
                    return row
            return None
        needle = " ".join(str(ref or "").split()).lower()
        if not needle:
            return None
        for row in reversed(live):
            hay = ("%s %s" % (row.get("label") or "",
                              row.get("info_wanted") or "")).lower()
            if needle in hay:
                return row
        return None
    except Exception:
        return None


def find_pictures(query, base=None):
    """Saved pictures whose label or info matches ``query`` (keyword
    search, most recent first). Deleted pictures are never found.
    Never raises."""
    try:
        words = _content_words(query)
        if not words:
            return []
        out = []
        for row in reversed(load_registry(base)):
            if row.get("deleted"):
                continue
            hay = ("%s %s" % (row.get("label") or "",
                              row.get("info_wanted") or "")).lower()
            if any(w in hay for w in words):
                out.append(row)
        return out
    except Exception:
        return []


def list_pictures(base=None):
    """All saved pictures (not deleted), most recent first."""
    try:
        return [row for row in reversed(load_registry(base))
                if not row.get("deleted")]
    except Exception:
        return []


def _describe(path, switches, describe_fn=None):
    """Describe a picture file (built-in colours/OCR + vision model
    when on). ``describe_fn`` is a test hook only. Never raises."""
    try:
        if describe_fn is not None:
            return (describe_fn(str(path), bool((switches or {}).get("vision_vlm")),
                                switches or {}) or "").strip()
        from tools import vision as _vision
        return (_vision.describe_picture(
            str(path), use_vlm=bool((switches or {}).get("vision_vlm")),
            switches=switches or {}) or "").strip()
    except Exception as exc:
        return "I could not describe that picture (%s)." % exc.__class__.__name__


def look_at_picture(ref, base=None, switches=None, describe_fn=None):
    """Look at a saved picture again and get the info from it.
    ``ref`` is an id or a label. Returns (ok, text, entry-or-None).
    Looking at it counts as a view (the registry is updated).
    Never raises."""
    try:
        entries = load_registry(base)
        entry = _find_entry(entries, ref)
        if entry is None:
            return False, "I could not find a saved picture like that.", None
        path = pictures_dir(base) / (entry.get("file") or "")
        if not path.is_file():
            return False, ("I remember saving a picture of %s, but the "
                           "file is gone." % (entry.get("label") or "that")), entry
        text = _describe(path, _switches(switches, base), describe_fn)
        if not text:
            return False, "I could not describe that picture.", entry
        try:
            entry["views"] = int(entry.get("views") or 0) + 1
            _save_registry(base, entries)
        except Exception:
            pass
        return True, text, entry
    except Exception:
        return False, "I could not look at that picture.", None


# --- Keep / delete / prune -----------------------------------------------


def keep_picture(ref, base=None):
    """Mark a picture "don't delete that one" — prune will never
    touch it. Returns (ok, message, entry-or-None). Never raises."""
    try:
        entries = load_registry(base)
        entry = _find_entry(entries, ref)
        if entry is None:
            return False, "I could not find a saved picture like that.", None
        entry["keep"] = True
        _save_registry(base, entries)
        return True, "I will keep the picture of %s." % (entry.get("label") or "that"), entry
    except Exception:
        return False, "I could not keep that picture.", None


def _archive_deletion(base, entry, reason):
    """Archive the MEMORY of a deleted picture to forever memory
    (kind "episodic", source "self-action") — the file is gone, the
    knowing is not. The store path follows the base (like board.py),
    so a test base never touches the live store. Best-effort; never
    raises, never blocks the delete."""
    try:
        from tools import forever_memory as _fm
        try:
            root = Path(base) if base else BASE
        except Exception:
            root = BASE
        mem_path = root / "self" / "memories.json"
        store = _fm.load_memories(mem_path)
        _fm.store_row(
            store,
            ("I saved a picture of %s (%s) and deleted the file "
             "because %s." % (entry.get("label") or "something",
                             entry.get("source") or "screen",
                             reason or "I did not need it anymore")),
            kind="episodic", importance=40, confidence=90,
            source="self-action",
            topic=" ".join((entry.get("label") or "").lower().split()[:4]))
        _fm.save_memories(store, mem_path)
    except Exception:
        pass


def delete_picture(ref, base=None, reason="", by_owner=False):
    """Delete a saved picture. The FILE is deleted; the registry entry
    stays (marked deleted, with the reason and when) and the MEMORY of
    it is archived to forever memory — so Wren still knows it had the
    picture and what it was about. Every deletion is recorded in the
    action ledger. Returns (ok, message, entry-or-None). Never raises."""
    try:
        reason = " ".join(str(reason or "").split())[:200] or "I did not need it anymore"
        entries = load_registry(base)
        entry = _find_entry(entries, ref)
        if entry is None:
            return False, "I could not find a saved picture like that.", None
        try:
            path = pictures_dir(base) / (entry.get("file") or "")
            if path.is_file():
                path.unlink()
        except Exception:
            pass
        entry["deleted"] = True
        entry["deleted_at"] = time.time()
        entry["deleted_reason"] = reason
        _save_registry(base, entries)
        _archive_deletion(base, entry, reason)
        try:
            from tools import action_ledger as _ledger
            _ledger.record(
                base, action="delete_picture",
                canonical="delete a saved picture",
                did="Deleted the picture of %s (%s)" % (
                    entry.get("label") or "something", reason),
                for_whom="owner", context="",
                source="asked" if by_owner else "own", outcome="ok")
        except Exception:
            pass
        return True, ("Deleted the picture of %s — %s."
                      % (entry.get("label") or "that", reason)), entry
    except Exception:
        return False, "I could not delete that picture.", None


def prune_for_room(base=None, switches=None):
    """Delete ONE saved picture to make room — the least important
    first: never a kept picture, then lowest importance, fewest
    views, oldest. Returns (entry-or-None, message). Nothing to
    delete returns (None, plain words). Never raises."""
    try:
        entries = load_registry(base)
        candidates = [row for row in entries
                      if not row.get("deleted") and not row.get("keep")]
        if not candidates:
            return None, "There is nothing I can delete to make room."
        candidates.sort(key=lambda row: (
            int(row.get("importance") or 40),
            int(row.get("views") or 0),
            float(row.get("at") or 0)))
        victim = candidates[0]
        _ok, message, entry = delete_picture(
            victim.get("id"), base=base,
            reason="I was running out of room", by_owner=False)
        return entry, message
    except Exception:
        return None, "I could not make room."


# --- Wren-initiated save (the "if it wants" gate) ------------------------


def decide_save(sight_text, source, switches=None, base=None):
    """Should Wren save a picture of this sight on its own? The gate,
    in code (mirrors thought_picture.is_vivid): the sight must be
    vivid/concrete enough to be worth remembering, new (not a
    near-duplicate of a picture saved in the last hour), and the
    switches must allow it. Returns (should_save, label, info_wanted).
    The label is the sight itself — the why and the what, in the
    sight's own words. Never raises."""
    try:
        sw = _switches(switches, base)
        ok, _reason = _gate(source, sw)
        if not ok:
            return False, "", ""
        text = " ".join(str(sight_text or "").split())
        if not text:
            return False, "", ""
        try:
            from tools import thought_picture as _tp
            if not _tp.is_vivid(text):
                return False, "", ""
        except Exception:
            pass
        # New: not a near-duplicate of a picture saved recently.
        words = set(_content_words(text))
        if words:
            now = time.time()
            for row in load_registry(base):
                if row.get("deleted"):
                    continue
                if now - float(row.get("at") or 0) > 3600:
                    continue
                old = set(_content_words(
                    "%s %s" % (row.get("label") or "",
                               row.get("info_wanted") or "")))
                if old and len(words & old) / len(words | old) > 0.7:
                    return False, "", ""
        return True, text[:200], text[:200]
    except Exception:
        return False, "", ""


def remember_sight(sight_text, source, switches=None, base=None,
                   capture_fn=None, at=None):
    """Wren-initiated save: decide whether this sight is worth
    remembering, and save it if so. Returns (ok, message,
    entry-or-None). The entry point the thinker calls. Never raises."""
    try:
        should, label, info = decide_save(sight_text, source,
                                          switches=switches, base=base)
        if not should:
            return False, "", None
        return save_picture(source, label, info, switches=switches,
                            base=base, capture_fn=capture_fn, at=at,
                            by_owner=False)
    except Exception:
        return False, "", None


# --- Chat door ------------------------------------------------------------


_SAVE_SCREEN_RES = (
    re.compile(r"\bremember\s+(this|what(?:'s| is) on the screen|the screen)\b", re.I),
    re.compile(r"\bsave\s+a\s+picture\s+of\s+(the\s+screen|this)\b", re.I),
    re.compile(r"\bsave\s+(this|a\s+picture\s+of\s+the\s+screen)\b", re.I),
)
_SAVE_CAMERA_RES = (
    re.compile(r"\btake\s+a\s+(picture|photo)\b.{0,40}\bremember\b", re.I),
    re.compile(r"\bremember\s+what\s+the\s+camera\s+sees\b", re.I),
    re.compile(r"\bsave\s+a\s+picture\s+from\s+the\s+camera\b", re.I),
)
_LIST_RES = (
    re.compile(r"\bwhat\s+pictures\s+have\s+you\s+saved\b", re.I),
    re.compile(r"\bshow\s+me\s+the\s+pictures\s+you\s+saved\b", re.I),
    re.compile(r"\blist\s+(the\s+)?pictures\b", re.I),
    re.compile(r"\bwhat\s+pictures\s+did\s+you\s+save\b", re.I),
)
_LOOK_RES = (
    re.compile(r"\b(?:show\s+me|look\s+at|describe|what\s+was)\s+the\s+picture\s+of\s+(.+)", re.I),
)
_DELETE_RES = (
    re.compile(r"\bdelete\s+the\s+picture\s+of\s+(.+)", re.I),
    re.compile(r"\bdelete\s+(that|the)\s+picture\b", re.I),
)
_KEEP_RES = (
    re.compile(r"\b(?:don't|do\s+not|never)\s+delete\s+(?:the\s+picture\s+of\s+)?(.+)", re.I),
    re.compile(r"\bkeep\s+the\s+picture\s+of\s+(.+)", re.I),
)


def handle_chat_turn(text, switches=None, base=None, capture_fn=None):
    """The chat door for saved pictures. Returns a reply or None
    (None means "not a saved-pictures turn — carry on to the brain").
    ``capture_fn`` is a test hook only. Never raises. Switch OFF is
    a plain refusal, never handed to the brain to guess at."""
    try:
        text = (text or "").strip()
        if not text:
            return None
        sw = _switches(switches, base)
        lowered = text.lower()
        # --- Keep / don't delete (owner) ---
        for rx in _KEEP_RES:
            m = rx.search(text)
            if m:
                ref = (m.group(1) or "").strip(" .!?'\"")
                if not ref:
                    return None
                _ok, message, _entry = keep_picture(ref, base=base)
                return message
        # --- Delete (owner) ---
        for rx in _DELETE_RES:
            m = rx.search(text)
            if m:
                ref = (m.group(1) or "").strip(" .!?'\"")
                if ref and ref not in ("that", "the"):
                    _ok, message, _entry = delete_picture(
                        ref, base=base, reason="you asked me to",
                        by_owner=True)
                    return message
                # "delete that picture" with no label: the latest one.
                pics = list_pictures(base)
                if not pics:
                    return "I have no saved pictures to delete."
                _ok, message, _entry = delete_picture(
                    pics[0].get("id"), base=base,
                    reason="you asked me to", by_owner=True)
                return message
        # --- Look at a picture again ---
        for rx in _LOOK_RES:
            m = rx.search(text)
            if m:
                ref = (m.group(1) or "").strip(" .!?'\"")
                if not ref:
                    return None
                _ok, description, entry = look_at_picture(
                    ref, base=base, switches=sw)
                if entry is None:
                    return description
                return ("The picture of %s:\n%s"
                        % (entry.get("label") or "that", description))
        # --- List ---
        for rx in _LIST_RES:
            if rx.search(text):
                pics = list_pictures(base)
                if not pics:
                    return "I have not saved any pictures yet."
                lines = ["Pictures I saved to remember:"]
                for row in pics:
                    lines.append("- %s (%s, %s)"
                                 % (row.get("label") or "a picture",
                                    row.get("source") or "screen",
                                    time.strftime("%b %d", time.localtime(
                                        float(row.get("at") or 0)))))
                return "\n".join(lines)
        # --- Save from the camera ---
        for rx in _SAVE_CAMERA_RES:
            if rx.search(text):
                _ok, message, _entry = save_picture(
                    "camera", "what the camera saw",
                    "what the camera saw — you asked me to remember it",
                    switches=sw, base=base, capture_fn=capture_fn,
                    by_owner=True)
                return message
        # --- Save from the screen ---
        for rx in _SAVE_SCREEN_RES:
            if rx.search(text):
                _ok, message, _entry = save_picture(
                    "screen", "what was on the screen",
                    "what was on the screen — you asked me to remember it",
                    switches=sw, base=base, capture_fn=capture_fn,
                    by_owner=True)
                return message
        # "remember this" with no screen/camera word: the screen is
        # what is in front of us unless the camera is the topic.
        if re.search(r"\bremember\s+this\b", lowered):
            _ok, message, _entry = save_picture(
                "screen", "what was on the screen",
                "what was on the screen — you asked me to remember it",
                switches=sw, base=base, capture_fn=capture_fn,
                by_owner=True)
            return message
        return None
    except Exception:
        return None
