"""Owner recognition — the safe version (Stage 5 S7).

Wren knows it is the owner sitting down, and knows trusted
people too — WITHOUT stored face or voice prints.

What this module is: the coordinator that ties the three
existing pieces together, and nothing else.
- The talker check (tools/speaker.py): typed turns already
  start as the owner; "talking as <name>" / "it's me" /
  "that is me again" say who is talking, in plain words.
- The voice separator (tools/voice_embedding.py): Guest
  Voice 1/2/3 labels for one session only, RAM only, plus
  mark_owner(label) — an explicit in-session owner mark
  that nothing ever called.
- The face tracker (tools/people_session.py): anonymous
  Face 1/2 labels for one session only, RAM only, plus
  mark_owner(label) (added in S7, mirroring the voice
  separator), and the told-name binding that already exists
  ("that is Face 1, Violet" + confirmation).

What S7 adds, and only this:
(a) DEVICE-AS-OWNER DEFAULT — input that comes from the
device itself counts as the owner unless someone says
otherwise: typed chat, the Listen button pressed on the
device, and the CLI listen loop the owner started on
their own PC. The default changes only on positive
evidence otherwise: the talker saying someone else is
talking ("talking as Violet", "a guest is talking"), or
the voice separator saying a different voice spoke when
an owner voice is already bound.
(b) SESSION-ONLY "IT'S ME" BINDING — one "it's me"
(spoken or typed) binds that session's voice label AND
face label to the owner for THAT SESSION ONLY, RAM only,
forgotten when the session ends, never written to disk,
never a stored print. One face in view binds directly;
several faces asks which one ("I see Face 1 and Face 2
— which one are you?"), and the answer binds it. A
"no" drops the question. Nothing is ever inferred from
a face or a voice: the binding is the person saying so.

HARD BOUNDARY (Noor, 2026-11-02): no learning or
recognition that identifies real people by face or
voice, no stored face/voice prints or templates, no
naming someone later from biometrics — even privately
or experimentally. Faces are counted and positioned,
never named from a face. A voice label is never linked
to a name, a face label, or a told-name memory row.
The owner mark is a session label, not an identity:
it dies with the session, it is never saved, and
saying "it's me" is taken at the speaker's word — the
same trust as typing it. It is a convenience, not a
lock: anyone could say it, so it never unlocks
anything and never stands in for a password.

Trusted people: a trusted person is known the way
they already were — by told name. "Talking as <name>"
for their words, and the face name binding ("that is
Face 1, Violet", confirmed) for their face, both for
this session only. Their voice is never named from a
voice label.

Hands-free (continuous listening) is NOT covered by
the device default: the microphone is open and anyone
in the room may speak, so a heard phrase with no voice
label is a guest turn, never the owner's facts. Turn
on voice separation and say "it's me" once, and the
voice label takes over for the Listen button and the
CLI listen loop. Without the separator running, a
heard phrase carries no label at all — this module
never guesses who spoke.

The voice separator needs sherpa-onnx and the
TitaNet-small model file in models/ (one-time install
on the owner's PC; see the Guide). Without them the
voice session refuses plainly and nothing is labelled
— this module never fakes separation, and the typed
and face bindings still work without it.

No file writes in this module: the owner marks live
in RAM in the separator and the face tracker, and die
with their sessions. The talker state is the one
exception, and it is not written here either — the
talker is loaded and saved through tools/speaker.py,
exactly as the chat path already does; a TalkerTracker
passed in is used as-is and never written.

Stdlib only. Never raises.
"""

import re

SOURCES = ("typed", "listen_button", "cli_listen", "handsfree")
DEVICE_SOURCES = ("typed", "listen_button", "cli_listen")

# An answer to "which face are you?": "Face 1", "the left
# one", "the right one", "the middle one" (three faces).
_FACE_NUM_RE = re.compile(r"face\s*(\d+)", re.I)
_LEFT_WORDS = ("the left one", "leftmost", "the one on the left",
                "left")
_RIGHT_WORDS = ("the right one", "rightmost",
                "the one on the right", "right")
_MIDDLE_WORDS = ("the middle one", "middle")
_NO_WORDS = ("no", "nope", "never mind", "nevermind")


class OwnerRecognition:
    """Who is talking, across the typed, listen-button, CLI
    listen, and hands-free paths — one rule, in one place.

    ``talker`` is an optional TalkerTracker to use as-is
    (tests, or a caller that owns persistence). Without one,
    the talker is loaded from ``talker_path`` (or the default
    self/talker.json) on each call and saved after a change —
    the same pattern the chat path already uses.
    ``separator`` is an optional EmbeddingVoiceSeparator,
    ``faces`` an optional SessionPeopleTracker, ``room`` an
    optional RoomVision (whose tracker is used when no faces
    tracker is given). All three are settable attributes: a
    caller refreshes them as sessions start and end."""

    def __init__(self, talker=None, talker_path=None,
                 separator=None, faces=None, room=None):
        self._talker_obj = talker
        self._talker_path = talker_path
        self.separator = separator
        self.faces = faces
        self.room = room
        self._pending_face = None  # {"labels": [...]} or None
        self._last_heard_speaker = None

    # --- plumbing --------------------------------------------------

    def _talker(self):
        """(talker, fresh): the held talker, or a fresh load
        from disk. A fresh load is saved after a change."""
        if self._talker_obj is not None:
            return self._talker_obj, False
        try:
            from tools import speaker as speakermod
            return speakermod.load_talker(self._talker_path), True
        except Exception:
            from tools import speaker as speakermod
            return speakermod.TalkerTracker(), True

    def _save_talker(self, talker, fresh):
        if not fresh:
            return
        try:
            from tools import speaker as speakermod
            speakermod.save_talker(talker, self._talker_path)
        except Exception:
            pass

    def _faces_tracker(self):
        """The face tracker: the explicit one, else the room
        vision's, else None. Never raises."""
        try:
            if self.faces is not None:
                return self.faces
            room = self.room
            if room is not None:
                return getattr(room, "tracker", None)
        except Exception:
            pass
        return None

    def _faces_in_view(self):
        """The anonymous face labels in the room right now."""
        try:
            tracker = self._faces_tracker()
            if tracker is None or not getattr(tracker, "active",
                                              False):
                return []
            return list(tracker.labels() or [])
        except Exception:
            return []

    # --- the face binding ------------------------------------------

    def bind_face_for_owner(self):
        """Bind the owner's face for this session only.

        One face in view binds directly. Several faces asks
        which one and holds the question (answer_face_question
        resolves it). No face session running, or no faces in
        view, binds nothing. Returns
        (bound_label_or_None, asked_bool, note). Never raises."""
        try:
            tracker = self._faces_tracker()
            if tracker is None or not getattr(
                    tracker, "active", False):
                return None, False, "no face session running"
            labels = list(tracker.labels() or [])
            if not labels:
                return None, False, "no faces in view"
            if len(labels) == 1:
                if tracker.mark_owner(labels[0]):
                    return labels[0], False, ""
                return None, False, "could not link that face"
            self._pending_face = {"labels": labels}
            return None, True, ""
        except Exception:
            return None, False, "could not link that face"

    def answer_face_question(self, text):
        """Answer a pending "which face are you?" question.

        Returns (handled, reply, bound_label_or_None). A "no"
        drops the question. A face that is not in view is not
        bound. Anything that is not an answer is not handled —
        the turn flows on as normal. Never raises."""
        try:
            if self._pending_face is None:
                return False, "", None
            labels = list(self._pending_face.get("labels") or [])
            low = (text or "").strip().lower()
            if low in _NO_WORDS:
                self._pending_face = None
                return True, "Understood — no face linked.", None
            pick = None
            m = _FACE_NUM_RE.search(low)
            if m:
                pick = "Face %s" % m.group(1)
            elif low in _LEFT_WORDS:
                pick = labels[0] if labels else None
            elif low in _RIGHT_WORDS:
                pick = labels[-1] if labels else None
            elif low in _MIDDLE_WORDS and len(labels) == 3:
                pick = labels[1]
            if pick is None or pick not in labels:
                return False, "", None
            tracker = self._faces_tracker()
            if tracker is not None and tracker.mark_owner(pick):
                self._pending_face = None
                return (True,
                        "Got it — %s is you for this session only."
                        % pick, pick)
            self._pending_face = None
            return (True,
                    "I could not link that face — try again when "
                    "you can see it.", None)
        except Exception:
            self._pending_face = None
            return True, "I could not link that face.", None

    @property
    def pending_face_question(self):
        """The face labels a pending question is asking about,
        or None. Read-only, for callers and tests."""
        if self._pending_face is None:
            return None
        return list(self._pending_face.get("labels") or [])

    def _display(self, label):
        """The session label to show for a voice label: the
        owner voice shows as 'Guest Voice N — Owner (this
        session)', anything else as its plain label. Never
        raises."""
        try:
            sep = self.separator
            if sep is not None and label not in (None, "uncertain"):
                return sep.display_label(label)
        except Exception:
            pass
        return label

    # --- heard phrases ----------------------------------------------

    def hear(self, text, label=None, source="handsfree",
             owner_names=None):
        """One heard phrase: who spoke it, and what to say back.

        Returns {"speaker", "reply", "display", "bound_voice",
        "bound_face", "asked_face"}: speaker is "owner" or
        "guest"; reply is set only when the phrase itself is a
        binding turn ("it's me", "talking as ...", "a guest is
        talking") and is what Wren says back instead of a brain
        reply; display is the session label to show ("Guest
        Voice 1 — Owner (this session)" when bound); bound_voice
        / bound_face are the labels bound by this turn, if any;
        asked_face is True when a face question was asked.
        Never raises."""
        try:
            return self._hear(text, label=label, source=source,
                              owner_names=owner_names)
        except Exception:
            return {"speaker": "guest", "reply": None,
                    "display": label, "bound_voice": None,
                    "bound_face": None, "asked_face": False}

    def _hear(self, text, label=None, source="handsfree",
              owner_names=None):
        text = (text or "").strip()
        result = {"speaker": "guest", "reply": None,
                  "display": label, "bound_voice": None,
                  "bound_face": None, "asked_face": False}
        # A pending "which face are you?" is answered first.
        if self._pending_face is not None:
            handled, reply, bound = self.answer_face_question(text)
            if handled:
                result["speaker"] = "owner"
                result["reply"] = reply
                result["bound_face"] = bound
                self._last_heard_speaker = "owner"
                return result
        # The talker check, in the same words as the typed path:
        # "it's me" / "talking as <name>" / "a guest is talking".
        # A change to the owner also tries the face binding.
        from tools import speaker as speakermod
        talker, fresh = self._talker()
        changed, treply = talker.parse_turn(
            text, owner_names=owner_names)
        if changed:
            self._save_talker(talker, fresh)
            result["speaker"] = talker.speaker_for_learn()
            result["reply"] = treply
            if talker.is_owner():
                # The voice binding: this phrase was spoken by
                # the voice in `label`, and the speaker just
                # said it is them — mark that label as the
                # owner voice for this session.
                voice_bound = self.bind_voice(label)
                result["bound_voice"] = voice_bound
                bound, asked, _note = self.bind_face_for_owner()
                result["bound_face"] = bound
                result["asked_face"] = asked
                parts = []
                if voice_bound:
                    parts.append("%s is you for this session."
                                 % voice_bound)
                if bound:
                    parts.append("%s is you for this session too."
                                 % bound)
                if asked:
                    labels = self.pending_face_question or []
                    parts.append("I see %s — which one are you?"
                                 % " and ".join(labels))
                if parts:
                    result["reply"] = (
                        (treply + " " + " ".join(parts))
                        if treply else " ".join(parts))
                result["display"] = self._display(label)
            self._last_heard_speaker = result["speaker"]
            return result
        # No talker change: resolve who spoke from the source
        # and the voice label.
        sep = self.separator
        owner_label = None
        try:
            if sep is not None:
                owner_label = sep.owner_label
        except Exception:
            owner_label = None
        result["display"] = self._display(label)
        if not talker.is_owner():
            # Someone else was named as the talker ("talking as
            # Violet", "a guest is talking" in an earlier turn):
            # a voice label never overrides a stated talker.
            result["speaker"] = "guest"
        elif source in DEVICE_SOURCES:
            # The owner pressed the Listen button, typed, or
            # started the listen loop on their own PC — that is
            # the owner, unless the separator says a different
            # voice spoke when an owner voice is already bound.
            if (owner_label is not None and label not in
                    (None, "uncertain") and label != owner_label):
                result["speaker"] = "guest"
            else:
                result["speaker"] = "owner"
        else:
            # Hands-free: the microphone is open and anyone in
            # the room may speak. Only the bound owner voice
            # counts as the owner; everything else is a guest
            # turn, never the owner's facts.
            if (owner_label is not None and label is not None
                    and label == owner_label):
                result["speaker"] = "owner"
            else:
                result["speaker"] = "guest"
        # The voice binding itself lives in the talker-change
        # branch above: an "it's me" phrase always changes the
        # talker (parse_turn matches it), so it binds there.
        # A phrase that reaches this point is an ordinary
        # turn, and the speaker is resolved from the source
        # and the label, as above.
        self._last_heard_speaker = result["speaker"]
        return result

    def bind_voice(self, label):
        """Bind one session voice label to the owner directly
        (no phrase). Returns the label when bound, else None.
        Used by callers that already know the label is the
        owner's — the "it's me" phrase route in hear() is the
        normal path. Never raises."""
        try:
            sep = self.separator
            if sep is None or label in (None, "uncertain"):
                return None
            if sep.mark_owner(label):
                return label
        except Exception:
            pass
        return None

    # --- typed turns --------------------------------------------------

    def typed(self, text, owner_names=None):
        """One typed turn, through the talker check, with the
        face binding on a change to the owner. Returns
        (changed, reply, speaker) — the same shape the chat
        path's talker branch uses. A pending face question is
        answered first. Never raises."""
        try:
            return self._typed(text, owner_names=owner_names)
        except Exception:
            return False, "", "owner"

    def _typed(self, text, owner_names=None):
        text = (text or "").strip()
        if self._pending_face is not None:
            handled, reply, _bound = self.answer_face_question(text)
            if handled:
                return True, reply, "owner"
        from tools import speaker as speakermod
        talker, fresh = self._talker()
        changed, treply = talker.parse_turn(
            text, owner_names=owner_names)
        speaker = talker.speaker_for_learn()
        reply = treply
        if changed:
            self._save_talker(talker, fresh)
            if talker.is_owner():
                bound, asked, _note = self.bind_face_for_owner()
                if bound:
                    reply = (
                        (treply + " %s is you for this session "
                         "too." % bound) if treply else
                        "%s is you for this session." % bound)
                elif asked:
                    labels = self.pending_face_question or []
                    reply = (
                        (treply + " I see %s — which one are you?"
                         % " and ".join(labels)) if treply else
                        "I see %s — which one are you?"
                        % " and ".join(labels))
        return changed, reply, speaker

    def speaker_for_learn(self):
        """The speaker learn_turn should receive for the
        current talker: "owner" only when the owner is
        talking. The heard attribution (hear()) can only
        restrict this — a heard guest turn is never filed
        as the owner's facts. Never raises."""
        try:
            talker, _fresh = self._talker()
            if not talker.is_owner():
                return "guest"
            if self._last_heard_speaker == "guest":
                return "guest"
            return "owner"
        except Exception:
            return "guest"

    def talker_name(self):
        """Who the talker currently is, as (role, name): the
        role is \"owner\", \"named other\", or \"guest\", and the
        name is the told name for a named other, else None.
        The always-listening loop uses it to bind a voice
        label to a told name on the turn that names them.
        Never raises."""
        try:
            talker, _fresh = self._talker()
            return talker.role, talker.name
        except Exception:
            return "guest", None

    # --- session -------------------------------------------------------

    def end_session(self):
        """End this recognition session: the pending face
        question is dropped. The voice and face marks die
        with THEIR sessions — the listen loop's
        separator.end_session() and the room vision's
        end_session() clear them — this module never ends
        a session it does not own. Never raises."""
        try:
            self._pending_face = None
            self._last_heard_speaker = None
        except Exception:
            pass
        return True

    def status(self):
        """The recognition state in plain words. Never raises."""
        try:
            talker, _fresh = self._talker()
            talker_desc = talker.describe()
        except Exception:
            talker_desc = "owner"
        try:
            sep = self.separator
            owner_voice = (sep.owner_label if sep is not None
                           else None)
            voices = (sep.labels() if sep is not None else [])
            sep_running = bool(sep is not None and sep.active)
        except Exception:
            owner_voice, voices, sep_running = None, [], False
        try:
            tracker = self._faces_tracker()
            owner_face = (tracker.owner_label
                          if tracker is not None else None)
            faces = (tracker.labels()
                     if tracker is not None else [])
        except Exception:
            owner_face, faces = None, []
        if owner_voice:
            voice_part = ("owner voice: %s" % owner_voice)
        elif sep_running:
            voice_part = ("voice separation running, no owner "
                          "voice bound yet — say \"it's me\"")
        else:
            voice_part = ("voice separation not running")
        if owner_face:
            face_part = "owner face: %s" % owner_face
        elif faces:
            face_part = ("faces in view: %s (no owner face bound)"
                         % ", ".join(faces))
        else:
            face_part = "no faces in view"
        text = ("Owner recognition: talking to %s. %s. %s."
                % (talker_desc, voice_part, face_part))
        return {"talker": talker_desc, "owner_voice": owner_voice,
                "owner_face": owner_face, "voices": voices,
                "faces": faces, "separation_running": sep_running,
                "pending_face_question": self.pending_face_question,
                "status": text}
