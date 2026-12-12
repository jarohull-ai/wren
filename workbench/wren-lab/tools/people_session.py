"""People session tracker + session name binding for Wren PC
(V15, #18).

RAM-only anonymous Face 1 / Face 2 labels, cleared at session
end, never linked to a face print or a biometric. A told name
binds to a Face label for that session only, after
confirmation — the binding dies with the session, and nothing
about a face is ever written to disk. While the session runs,
a face shows as its told name, or as Person 1 / Person 2
when nobody has named it yet (Nov 28, V40.2 — Q1:
session-only face-name matching, accepted by Bunny). The
name and what the person said stay in conversation memory;
the face link itself never leaves the session.

Labels are overlap-stable within the session (Nov 28, V40.2
— label fix): a face keeps its label while its box still
overlaps the old one, a face that blinks off for a frame or
two keeps its label, and a genuinely new face gets a fresh
label that is never reused in this session — so a name bound
to a label can never slide onto a different person when a
new face enters on the left. A face gone longer than the
grace window retires its label; if it comes back it is a
new face and is asked about again. That is deliberate: reusing
a label would be re-identifying a returning face by box
position, and a stale name must never point at a possibly
different person.

Needs a camera (#17's gate): without one, the tracker refuses
plainly. Faces come from the caller's detector (OpenCV when
present); this module is the labels, the session, and the
binding — it never touches a camera itself.

Stdlib only. Never raises.
"""

import re
import time

# How long a pending "Is Person N X?" question stays
# answerable: one turn, with a 120-second backstop. A "yes"
# after that binds nothing — the owner has to name the face
# again. (Nov 28, V40.2 — voice name binding, §11.)
_PENDING_TIMEOUT_SECONDS = 120.0

# Overlap-stable labels (Nov 28, V40.2 — label fix):
# a face in view keeps its label when its box overlaps the
# old one by more than _MATCH_IOU; a face that blinked off
# reclaims its label only on a stricter overlap
# (_RECLAIM_IOU), so a new person standing near where
# someone just was cannot steal a held label; a face
# missing for more than _LOST_GRACE_FRAMES frames retires
# its label for good. All in RAM, all forgotten at session
# end — this is within-session tracking, never
# identification, and never anything stored.
_MATCH_IOU = 0.25
_RECLAIM_IOU = 0.5
_LOST_GRACE_FRAMES = 2


class SessionPeopleTracker:
    """Anonymous faces in this session only. A face is a
    bounding box; its label follows the person by box
    overlap, not by screen position. start() begins a
    session, end_session() clears every label. Nothing is
    stored anywhere else."""

    def __init__(self):
        self.active = False
        self.faces = {}  # label -> {"box": (x, y, w, h), "seen": n}
        self._owner_label = None  # a session label, or None
        # Labels held through a brief detection gap:
        # label -> {"box", "seen", "missed"}.
        self._lost = {}
        # Next fresh label number. Never reused in a
        # session; reset by start()/end_session().
        self._next_label = 1

    def start(self):
        self.active = True
        self.faces = {}
        self._owner_label = None
        self._lost = {}
        self._next_label = 1
        return True

    def end_session(self):
        self.active = False
        self.faces = {}
        self._owner_label = None
        self._lost = {}
        self._next_label = 1
        return True

    def update(self, boxes):
        """Feed the detected face boxes [(x, y, w, h), ...].
        Labels are overlap-stable within the session: a face
        keeps its label while its box still overlaps the old
        one; a face that blinks off for a frame or two keeps
        its label too (grace window, stricter overlap to
        reclaim); a genuinely new face gets a fresh label
        that is never reused in this session, so a name
        bound to a label can never slide onto a different
        person when a new face enters on the left. A face
        gone longer than the grace window retires its label
        — if it comes back it is a new face and is asked
        about again. Returns {label: box}."""
        if not self.active:
            return {}
        boxes = sorted(boxes or [], key=lambda b: b[0])
        # 1. Match each box to a face in view, best overlap
        # first, so two boxes never claim one face.
        pairs = []
        for i, box in enumerate(boxes):
            for label, old in self.faces.items():
                iou = _iou(box, old["box"])
                if iou > _MATCH_IOU:
                    pairs.append((iou, i, label))
        pairs.sort(key=lambda p: p[0], reverse=True)
        claimed_boxes = set()
        claimed_labels = set()
        new_faces = {}
        for _iou_v, i, label in pairs:
            if i in claimed_boxes or label in claimed_labels:
                continue
            claimed_boxes.add(i)
            claimed_labels.add(label)
            old = self.faces[label]
            new_faces[label] = {"box": boxes[i],
                                "seen": old.get("seen", 0) + 1}
        # 2. Unmatched boxes: a face that blinked off for a
        # frame or two reclaims its label — strictly, so a
        # new person standing near where someone just was
        # cannot steal a held label.
        for i, box in enumerate(boxes):
            if i in claimed_boxes:
                continue
            best = None
            best_iou = 0.0
            for label, lost in self._lost.items():
                iou = _iou(box, lost["box"])
                if iou > best_iou:
                    best_iou = iou
                    best = label
            if best is not None and best_iou > _RECLAIM_IOU:
                claimed_boxes.add(i)
                lost = self._lost.pop(best)
                new_faces[best] = {"box": box,
                                   "seen": lost.get("seen", 0) + 1}
        # 3. Still unmatched: a genuinely new face. Fresh
        # label, never reused in this session.
        for i, box in enumerate(boxes):
            if i in claimed_boxes:
                continue
            label = "Face %d" % self._next_label
            self._next_label += 1
            new_faces[label] = {"box": box, "seen": 1}
        # 4. Faces with no match are held briefly, in case
        # the detector blinked; past the grace their label
        # retires and is never used again.
        lost = {}
        for label, old in self.faces.items():
            if label in claimed_labels:
                continue
            lost[label] = {"box": old["box"],
                           "seen": old.get("seen", 0), "missed": 1}
        for label, old in self._lost.items():
            missed = old.get("missed", 0) + 1
            if missed <= _LOST_GRACE_FRAMES:
                lost[label] = {"box": old["box"],
                               "seen": old.get("seen", 0),
                               "missed": missed}
        self._lost = lost
        self.faces = new_faces
        return {label: info["box"]
                for label, info in self.faces.items()}

    def held_labels(self):
        """Labels held through a brief detection gap (grace
        window): the face is not in view this frame, but its
        label is not retired yet. The room pipeline uses this
        so a face that blinked off for a frame is not
        announced as entering again when it comes back.
        Never raises."""
        try:
            return sorted(self._lost.keys())
        except Exception:
            return []

    def labels(self):
        return sorted(self.faces.keys())

    def count(self):
        return len(self.faces)

    @property
    def owner_label(self):
        """The face label marked as the owner this session,
        or None. A session label only — never a name, never
        a template, never stored anywhere."""
        return self._owner_label

    def mark_owner(self, label):
        """Explicit in-session owner mark only, mirroring
        the voice separator's mark_owner (Stage 5 S7).
        Returns True if the label is a real face in this
        session and was marked, else False (no session,
        unknown label). Never called automatically by
        anything in this module — the caller says "it's me"
        and the owner-recognition coordinator calls this.
        Clears with end_session()."""
        if not self.active or label is None:
            return False
        if label not in self.faces:
            return False
        self._owner_label = label
        return True

    def display_label(self, label):
        """What the UI shows for a session label: the owner
        face shows as 'Face N — Owner (this session)',
        everything else as its plain Face label."""
        if label is not None and label == self._owner_label:
            return "%s — Owner (this session)" % label
        return label


def _iou(a, b):
    """Intersection over union of two (x, y, w, h) boxes,
    0.0 when they do not overlap. Never raises."""
    try:
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        x0 = max(ax, bx)
        y0 = max(ay, by)
        x1 = min(ax + aw, bx + bw)
        y1 = min(ay + ah, by + bh)
        if x1 <= x0 or y1 <= y0:
            return 0.0
        inter = (x1 - x0) * (y1 - y0)
        union = aw * ah + bw * bh - inter
        if union <= 0:
            return 0.0
        return inter / float(union)
    except Exception:
        return 0.0


def person_label(label):
    """The display label for a Face label: "Face 2" shows as
    "Person 2" (Nov 28, V40.2 — Q1: unnamed people are Person
    1, Person 2, in-session). Anything that is not a Face label
    passes through unchanged. Never raises."""
    try:
        m = re.match(r"^Face\s*(\d+)$", (label or "").strip())
        if m:
            return "Person %s" % m.group(1)
    except Exception:
        pass
    return label


BIND_RE = re.compile(
    r"^\s*(?:that(?:'s| is)|this is|call)\s+((?:face|person)\s*\d+),?\s+"
    r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})\s*$", re.I)

# A bare name as the answer to "Who is that?" — "Violet",
# "That's Violet". Only ever matched when the room just asked
# about a face (see BindingChatFlow.note_asked): a bare name in
# ordinary chat is never swallowed by the binding flow. The
# filler prefix ("that's", "this is", "it's") matches either
# capitalisation; the NAME itself must start capitalised —
# a bare lowercase word is ordinary chat, never a name.
_BARE_NAME_RE = re.compile(
    r"^\s*(?:[Tt]hat(?:'s| is)|[Tt]his is|[Ii]t(?:'s| is))?\s*"
    r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})\s*$")

# Words that are never a bare name: a bare yes/no after the
# room asked "Who is that?" is not a name — nor is a shrug.
_NOT_A_NAME = frozenset({"yes", "yeah", "no", "nope", "confirm",
                         "never mind", "ok", "okay", "dunno",
                         "don't know", "dont know", "not sure",
                         "no idea", "no clue", "hmm", "maybe"})


class BindingChatFlow:
    """Bind a told name to a Face label for this session only,
    after confirmation. The binding is a dict label -> name in
    RAM; end_session() clears it with the tracker. A name is
    never a biometric and never leaves the session.

    The room asks "Who is that?" when an unnamed face appears;
    note_asked() records which face the question was about, so
    a bare "That's Violet" answer binds that face (after the
    usual confirmation). The question is only ever answered
    for a face still in view, and only while it is still
    unnamed. A pending confirmation lives one turn, with a
    120-second backstop, and the confirm re-checks the face
    is still in view — a late "yes", or a "yes" after the
    face left, binds nothing."""

    def __init__(self, tracker):
        self.tracker = tracker
        self.bindings = {}  # label -> name
        # (label, name, note, monotonic) awaiting confirmation.
        # The note is a relation the caller already pulled off
        # the turn ("my girlfriend"); it rides the pending and
        # is filed with the name when the owner confirms.
        self._pending = None
        self._pending_subject = None  # label the room just asked about
        # The last binding a "yes" confirmed, (label, name,
        # note) — the chat turn reads this after handle() and
        # files the NAME in the people record (forever memory).
        # The face label never leaves this object: the record
        # holds the name only, never the face it was bound to.
        self.last_bound = None

    def clear_pending(self):
        """Drop the pending question and which face it was
        about. A later name starts a fresh question. Never
        raises."""
        self._pending = None
        self._pending_subject = None
        return True

    def note_asked(self, label):
        """The room just asked "Who is that?" about ``label``:
        a bare name next binds that face (after confirmation).
        A face that already has a name is never asked about, so
        this is a no-op for a named face. Never raises."""
        try:
            if label in self.tracker.labels() \
                    and label not in self.bindings:
                self._pending_subject = label
        except Exception:
            pass

    def display(self, label):
        """What the owner sees for a face: its told name, or
        Person N when nobody has named it yet — with the owner
        suffix when the face is the owner's. Never raises."""
        try:
            name = self.bindings.get(label)
            base = name if name else person_label(label)
            if label is not None \
                    and label == self.tracker.owner_label:
                return "%s — Owner (this session)" % base
            return base
        except Exception:
            return label

    def handle(self, text, note="", now=None):
        """Handle a binding turn. Returns (handled, reply).
        Two steps: "that is Person 1, Violet" asks for
        confirmation; "yes" confirms it. A bare "That's Violet"
        also asks, when the room just asked "Who is that?"
        about a face still in view. ``note`` is a relation the
        caller already pulled off the turn ("my girlfriend") —
        it rides the pending and is filed with the name when
        the owner confirms. The pending lives one turn, with
        a 120-second backstop: a late "yes", a "yes" after the
        face left the room, or any other answer on the next
        turn binds nothing, and the turn falls through to
        ordinary handling. ``now`` is the monotonic clock, for
        tests; it defaults to time.monotonic()."""
        now = now if now is not None else time.monotonic()
        text = (text or "").strip()
        low = text.lower()
        if self._pending is not None:
            label, name, note0, asked = self._pending
            if now - asked > _PENDING_TIMEOUT_SECONDS:
                # The question went stale: a late "yes" is not
                # a binding. The turn falls through to
                # ordinary handling below.
                self._pending = None
            elif low in ("yes", "yeah", "yes please",
                         "confirm", "that's right"):
                self._pending = None
                if label not in self.tracker.labels():
                    # The face left between the question and
                    # the answer: refuse plainly, never bind
                    # a name to a face that is not there.
                    self._pending_subject = None
                    return True, ("They have left the room — I "
                                  "won't link a name to a face I "
                                  "can't see.")
                if self._pending_subject == label:
                    self._pending_subject = None
                self.bindings[label] = name
                self.last_bound = (label, name, note0)
                return True, ("Got it — %s is %s for this session "
                              "only. I will forget the link when "
                              "the session ends. If %s speaks, ask "
                              "them to say \"I'm %s\" once so I "
                              "know their voice too."
                              % (person_label(label), name, name,
                                 name))
            elif low in ("no", "nope", "never mind"):
                self._pending = None
                self._pending_subject = None
                return True, "Understood — no name linked."
            else:
                # Anything else on the next turn is not an
                # answer: the pending question is dropped,
                # and the turn is ordinary chat.
                self._pending = None
        m = BIND_RE.match(text)
        if m:
            num = re.search(r"(\d+)", m.group(1))
            label = "Face %s" % num.group(1) if num else m.group(1).strip()
            name = m.group(2).strip()
            if label not in self.tracker.labels():
                return True, ("I do not see %s right now — I only link a "
                              "name to a face I can see in this session."
                              % person_label(label))
            if label == self._pending_subject:
                self._pending_subject = None
            self._pending = (label, name, note, now)
            return True, ("Is %s %s? Say yes to link the name for this "
                          "session only." % (person_label(label), name))
        if self._pending_subject is not None:
            subject = self._pending_subject
            if subject not in self.tracker.labels() \
                    or subject in self.bindings:
                self._pending_subject = None
            elif low not in _NOT_A_NAME:
                m2 = _BARE_NAME_RE.match(text)
                if m2:
                    name = m2.group(1).strip()
                    self._pending = (subject, name, note, now)
                    self._pending_subject = None
                    return True, ("Is %s %s? Say yes to link the name "
                                  "for this session only."
                                  % (person_label(subject), name))
        return False, ""

    def name_for(self, label):
        return self.bindings.get(label)

    def end_session(self):
        self.bindings = {}
        self._pending = None
        self._pending_subject = None
        self.last_bound = None
        return True
