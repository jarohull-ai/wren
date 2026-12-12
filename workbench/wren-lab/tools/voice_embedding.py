"""Anonymous session voice separation — EMBEDDING route.

Ported 2026-11-09 from Neuro Sentin PC's neuro_sentin/voice_embedding.py
(Bunny: "put it in the ones that it can go in", 2026-11-09 ~17:49) —
same thresholds, same rules, same Guest Voice labels, native to Wren
(Python like the PC; no code copied between platforms means no
copying between PLATFORMS — the PC and Wren PC are both Python, and
the logic ports while the surface stays Wren's own: the CLI, not a
GUI). The PC's voice_session.py prototype (pitch/spectral route) is
deliberately NOT ported: its own docstring says it merges plausible
real voices and must not stand in for real separation.

SCOPE, HARD BOUNDARY: this module separates spoken turns by speaker
anonymously inside one session only. It does NOT identify anyone.
- No voice prints are STORED: embeddings live in RAM only, in the
  anchor list, and end_session() clears them. Nothing is written to
  disk by this module (no file operations at all here), nothing
  persists across sessions, and no label is ever linked to a name,
  a face label, or a told-name memory row.
- The embedding backend is OPTIONAL and never faked: if sherpa-onnx
  or the TitaNet-small model file is missing, the caller must say
  so and label nothing. There is deliberately NO pitch/spectral
  fallback — the earlier voice_session.py prototype proved that
  route merges plausible real voices (110 Hz vs 125 Hz) and must
  not silently stand in for real separation.

METHOD, AND THE EVIDENCE FOR IT: per-utterance speaker embeddings
from sherpa-onnx + NeMo TitaNet-small (nemo_en_titanet_small.onnx,
40 MB, CPU, from the sherpa-onnx speaker-recongition-models
release), clustered in-session only by cosine similarity.
Measured in this sandbox on sherpa's public test recordings of
three real speakers (fangjun / leijun / liudehua, full utterances
2.2–8.2 s): same-speaker cosine 0.66–0.79, different-speaker
0.06–0.33 — a clean gap. Thresholds below sit inside that gap
and were NOT tuned on real English voices on a real PC mic:
that proof is still the T430 gate, and the Guide says so.
Sequential simulation on those recordings (5 utterances + 1
mixed + 1 short) labelled 5/5 correctly, the mixed segment
uncertain by the overlap guard, and the 0.5 s segment uncertain
by the short rule. Noise is the known weak spot: adding white
noise at 0.05 scale dropped a same-speaker cosine to ~0.50 and
at 0.10 to ~0.34, so heavy noise yields "uncertain" (safe) or,
at the boundary, a split — never a confident wrong label.

RULES (in order):
  inactive            -> uncertain
  duration < 1.0 s    -> uncertain ("short": embeddings degrade
                         sharply below 1 s)
  second-best >= 0.35 -> uncertain ("overlap guard": a mixed
                         segment is close to TWO anchors at once;
                         a clean segment's second-best measured
                         <= 0.33 on the test set)
  best >= 0.50 and margin (best - second) >= 0.20 -> that voice
  duration >= 2.0 s and best <= 0.30 -> new anonymous voice
  otherwise           -> uncertain, AND the segment is held as
                         a PENDING candidate (see below)
PENDING CANDIDATE: the 0.30–0.50 zone is genuinely ambiguous —
it holds both a new speaker (best ~0.32 in the test set) and a
heavily-noised known speaker (best ~0.34). Lowering the new-voice
threshold to 0.35 would split noisy known speakers; keeping it
at 0.30 would never recognise a new speaker in that zone. So a
single ambiguous segment is held, not labelled. If a LATER
segment matches the pending one better than it matches any
anchor (pending cosine >= 0.50 and > best anchor cosine), the
pair becomes a new voice (anchor = normalised mean of the
two). If instead a later segment assigns to an existing voice,
the pending candidate is discarded. Two mutually-close
ambiguous segments can still split a heavily-noised speaker —
that is the documented noise limit, and it takes two
utterances, not one.
The first segment of a session (duration >= 1.0 s) becomes
Guest Voice 1. A short first segment forms NO anchor.
"""

import io
import math
import wave
from pathlib import Path

MODEL_FILENAME = "nemo_en_titanet_small.onnx"
SAMPLE_RATE = 16000
MIN_SECONDS = 1.0
NEW_MIN_SECONDS = 2.0
ASSIGN = 0.50
MARGIN = 0.20
NEW_MAX = 0.30
OVERLAP_SECOND = 0.35


def default_model_paths(app_root=None, data_dir=None):
    """Candidate locations for the TitaNet-small model file, in order.

    The model is NOT bundled (40 MB) and is never downloaded by
    this module: the user downloads it once into models/ (see
    Guide). Returns a list of Paths; the caller picks the first
    that exists. app_root defaults to the Wren tree root (the
    parent of tools/).
    """
    if app_root is None:
        app_root = Path(__file__).resolve().parent.parent
    paths = []
    paths.append(Path(app_root) / "models" / MODEL_FILENAME)
    if data_dir is not None:
        paths.append(Path(data_dir) / "models" / MODEL_FILENAME)
    paths.append(Path("models") / MODEL_FILENAME)
    return paths


def sherpa_available():
    """True if sherpa_onnx imports, else (False, reason)."""
    try:
        import sherpa_onnx  # noqa: F401
        return True, ""
    except Exception as exc:
        return False, f"sherpa-onnx is not installed ({exc.__class__.__name__})"


def sherpa_embed_fn(model_path):
    """Return embed_fn(samples, sample_rate) -> normalised embedding.

    Raises RuntimeError with a plain reason if sherpa-onnx is
    missing or the model file cannot be loaded. The returned
    function keeps no state and writes nothing.
    """
    ok, reason = sherpa_available()
    if not ok:
        raise RuntimeError(reason)
    import sherpa_onnx

    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(model_path), num_threads=2, debug=False
    )
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)

    def embed_fn(samples, sample_rate):
        stream = extractor.create_stream()
        stream.accept_waveform(sample_rate, [float(x) for x in samples])
        stream.input_finished()
        emb = [float(x) for x in extractor.compute(stream)]
        norm = math.sqrt(sum(x * x for x in emb))
        if norm <= 0:
            return None
        return [x / norm for x in emb]

    return embed_fn


def wav_to_samples(wav_bytes):
    """Decode WAV bytes to (sample_rate, mono float samples).

    Accepts 16-bit PCM, mono or stereo (stereo is averaged to
    mono). Returns (None, None, reason) for anything else —
    the caller then labels the phrase uncertain, never guesses.
    Stdlib only.
    """
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as w:
            channels = w.getnchannels()
            width = w.getsampwidth()
            rate = w.getframerate()
            frames = w.readframes(w.getnframes())
        if width != 2 or channels not in (1, 2):
            return None, None, "unsupported WAV format (need 16-bit mono/stereo)"
        import array as _array

        raw = _array.array("h")
        raw.frombytes(frames)
        if _array.array("h").itemsize != 2:
            raw.byteswap()
        vals = [x / 32768.0 for x in raw]
        if channels == 2:
            vals = [(vals[i] + vals[i + 1]) / 2.0 for i in range(0, len(vals) - 1, 2)]
        return rate, vals, ""
    except Exception as exc:
        return None, None, f"unreadable WAV ({exc.__class__.__name__})"


def _cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


class EmbeddingVoiceSeparator:
    """In-memory-only anonymous voice labelling for one session.

    label_embedding(embedding, duration_seconds) returns
    (label, detail) where label is "Guest Voice 1", "Guest Voice 2",
    ... or "uncertain" and detail carries cosine/margin/reason for the
    UI to show. Anchors are the first embedding of each anonymous
    voice, RAM only. end_session() clears them.

    Guest Voice numbering is assigned in order of first appearance
    WITHIN the session and resets completely at session end: the next
    session starts again at Guest Voice 1. The owner role is
    session-only and explicit only: mark_owner(label) marks one
    session cluster as "Owner (this session)" — it is NEVER inferred
    from a stored name (this class has no store reference at all, so
    it cannot read one), never attached automatically, and it clears
    with end_session(). If nobody is marked, every cluster is simply
    a Guest Voice. Labels are never written to disk, never linked to
    a face label, and never linked to a told-name memory row.
    """

    def __init__(self):
        self.active = False
        self._anchors = []  # [{"label": "Guest Voice 1", "embedding": [...]}]
        self._pending = None  # {"embedding": [...]} or None
        self._owner_label = None  # a session label, or None

    def start(self):
        self.active = True
        self._anchors = []
        self._pending = None
        self._owner_label = None
        return True

    def end_session(self):
        cleared = len(self._anchors)
        self._anchors = []
        self._pending = None
        self._owner_label = None
        self.active = False
        return cleared

    def labels(self):
        return [a["label"] for a in self._anchors]

    def display_label(self, label):
        """What the UI shows for a session label: the owner cluster
        shows as 'Guest Voice N — Owner (this session)', everything
        else as its plain Guest Voice label."""
        if label is not None and label == self._owner_label:
            return f"{label} — Owner (this session)"
        return label

    @property
    def owner_label(self):
        return self._owner_label

    def mark_owner(self, label):
        """Explicit in-session owner mark only. Returns True if the
        label is a real cluster in this session and was marked, else
        False (no session, unknown label, or 'uncertain' never mark).
        Never called automatically by anything in this module."""
        if not self.active or label in (None, "uncertain"):
            return False
        if label not in self.labels():
            return False
        self._owner_label = label
        return True

    def summary(self):
        if not self.active:
            return "Session voices: no voice session active."
        if not self._anchors:
            return "Session voices: session active, no voices yet."
        shown = ", ".join(self.display_label(a["label"]) for a in self._anchors)
        return "Session voices: " + shown + " (anonymous, this session only)"

    def label_embedding(self, embedding, duration):
        """Label one utterance's normalised embedding."""
        if not self.active:
            return "uncertain", {"reason": "no voice session active"}
        if embedding is None:
            return "uncertain", {"reason": "no embedding (backend failed)"}
        if duration < MIN_SECONDS:
            return "uncertain", {"reason": "short (under 1 s)"}
        if not self._anchors:
            self._anchors.append({"label": "Guest Voice 1", "embedding": list(embedding)})
            return "Guest Voice 1", {"reason": "first voice in session", "cosine": 1.0, "margin": 0.0}
        sims = sorted(
            ((_cosine(embedding, a["embedding"]), a["label"]) for a in self._anchors),
            reverse=True,
        )
        best, best_label = sims[0]
        second = sims[1][0] if len(sims) > 1 else -1.0
        margin = best - second
        detail = {"cosine": round(best, 3), "second": round(second, 3), "margin": round(margin, 3)}
        if second >= OVERLAP_SECOND:
            detail["reason"] = "overlap guard (close to two voices at once)"
            return "uncertain", detail
        if best >= ASSIGN and margin >= MARGIN:
            # A confident assignment discards any pending candidate:
            # the pending speaker, if real, will speak again.
            self._pending = None
            detail["reason"] = "assigned to nearest voice"
            return best_label, detail
        if duration >= NEW_MIN_SECONDS and best <= NEW_MAX:
            label = f"Guest Voice {len(self._anchors) + 1}"
            self._anchors.append({"label": label, "embedding": list(embedding)})
            self._pending = None
            detail["reason"] = "new voice (far from every voice so far)"
            return label, detail
        # Ambiguous zone: hold as a pending candidate, or confirm
        # a pending candidate with a second mutually-close segment.
        if self._pending is not None:
            pending_cos = _cosine(embedding, self._pending["embedding"])
            if pending_cos >= ASSIGN and pending_cos > best:
                mean = [ (x + y) / 2.0 for x, y in zip(embedding, self._pending["embedding"]) ]
                norm = math.sqrt(sum(x * x for x in mean))
                mean = [x / norm for x in mean] if norm > 0 else list(embedding)
                label = f"Guest Voice {len(self._anchors) + 1}"
                self._anchors.append({"label": label, "embedding": mean})
                self._pending = None
                detail["reason"] = "new voice (two mutually-close ambiguous segments)"
                detail["pending_cosine"] = round(pending_cos, 3)
                return label, detail
        self._pending = {"embedding": list(embedding)}
        detail["reason"] = "ambiguous (held as pending candidate, not labelled)"
        return "uncertain", detail

    def label_samples(self, samples, sample_rate, embed_fn):
        """Label one utterance's raw samples via an embed_fn.

        Returns ("uncertain", reason) without calling the backend
        if the rate is not 16 kHz — the TitaNet model expects
        16 kHz and the production capture path converts to it.
        """
        if sample_rate != SAMPLE_RATE:
            return "uncertain", {"reason": f"unsupported rate {sample_rate} (need 16000)"}
        duration = len(samples) / float(sample_rate)
        if duration < MIN_SECONDS:
            # Short rule applies before any backend call, so a
            # 0.5 s snippet never forms an anchor or a label.
            if not self.active:
                return "uncertain", {"reason": "no voice session active"}
            return "uncertain", {"reason": "short (under 1 s)"}
        try:
            embedding = embed_fn(samples, sample_rate)
        except Exception as exc:
            return "uncertain", {"reason": f"embedding failed ({exc.__class__.__name__})"}
        return self.label_embedding(embedding, duration)
