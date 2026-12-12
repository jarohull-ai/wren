"""The senses stream (proactive chattiness rework, Nov 13, 2026;
always-aware plan A1).

One rolling record every sense writes into as short text lines
with a source tag and a time — camera ("seen on camera"), screen
("screen changed" / OCR text), audio ("heard: ..."), room
("someone came in"), game ("score jumped"), research ("looked
up ..."). The stream is the record: everything lands, cheaply.
The thinker SAMPLES from it — only some lines become thoughts.

The stream is a file (self/senses_stream.json), last 200 lines
or last 2 hours, whichever comes first — a window, not a log
that grows forever. File-backed so the GUI tick, the CLI tick,
and the voice loop all read the same stream.

Selection (§12.1 of the design note) is three cheap rule-tests
on each line, BEFORE any model is involved — rules, not a model
call, because they run on every line and must cost nothing:

- NEWNESS: meaningful change. Fewer than 3 new content words
  vs the last line from the same source = the same scene
  continuing — log it, do not score it.
- RELEVANCE: names a person in the people book, a topic in
  open curiosities / interests / loops, the current thread,
  or something she asked Wren to watch.
- FEELING, via three computable proxies: a FIRST (never seen
  before), a BIG JUMP (a score jump of 100+, a sudden loud
  noise, a long silence after noise), a PATTERN BREAK (the
  thing that was happening stopped).

Repetition is prevented by CONTENT, not the clock: a line whose
content words overlap the last SPOKEN observation by more than
70% is the same observation, already said.

The three-way decide (§12.3) runs per candidate with the moment
as an input: speak now / stay quiet / remember for later. The
decide is rules too — the brain only ever touches the CHOSEN
thought (§12.7). No per-hour limits of any kind (Bunny, Nov 13
~23:34): Wren decides the timing itself.

Stdlib only. Never raises.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
STREAM_FILE = SELF_DIR / "senses_stream.json"

MAX_LINES = 200
WINDOW_SECONDS = 2 * 60 * 60
DENSITY_WINDOW_SECONDS = 10 * 60
MIN_NEW_CONTENT_WORDS = 3
REPEAT_OVERLAP = 0.7
BIG_SCORE_JUMP = 100

STOPWORDS = frozenset((
    "a", "an", "the", "is", "are", "was", "were", "be", "been",
    "it", "its", "this", "that", "these", "those", "i", "you",
    "he", "she", "we", "they", "my", "your", "his", "her",
    "our", "their", "of", "to", "in", "on", "at", "for", "with",
    "and", "or", "but", "if", "when", "where", "why", "how",
    "what", "who", "which", "not", "no", "yes", "so", "very",
    "just", "now", "then", "there", "here", "from", "by", "as",
    "an", "am", "do", "does", "did", "have", "has", "had",
    "can", "could", "will", "would", "should", "me", "him",
    "them", "us", "about", "into", "over", "under", "up", "down",
    "out", "off", "again", "once", "all", "any", "some", "more",
    "most", "other", "than", "too", "very", "said", "says",
))

_WORD_RE = re.compile(r"[a-z0-9']+")
_SCORE_RE = re.compile(r"(?:score|points?)\s*[:\-]?\s*(\d+)", re.I)
_LOUD_MARKERS = ("loud", "bang", "crash", "sudden", "scream", "shout")
_STOP_MARKERS = ("stopped", "ended", "closed", "left", "gone",
                 "finished", "over", "quit", "disappeared", "went away")


def stream_path(base=None):
    """The stream file path for a tree base (None = this tree)."""
    if base is None:
        return STREAM_FILE
    return Path(base) / "self" / "senses_stream.json"


def _blank():
    return {"lines": []}


def _load(path=None):
    path = Path(path) if path else STREAM_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict):
        return _blank()
    lines = data.get("lines")
    if not isinstance(lines, list):
        return _blank()
    return {"lines": [dict(l) for l in lines if isinstance(l, dict)]}


def _save(data, path=None):
    path = Path(path) if path else STREAM_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _prune(lines, now=None):
    """Keep the last MAX_LINES lines inside the window."""
    now = now if now is not None else time.time()
    kept = [l for l in lines
            if now - float(l.get("at") or 0) <= WINDOW_SECONDS]
    return kept[-MAX_LINES:]


def record(source, text, kind=None, at=None, path=None):
    """One line in the stream: every sense writes here, cheaply.
    Returns the line dict, or None when there is nothing to
    record (empty text is not a line). Never raises."""
    try:
        text = (text or "").strip()
        if not text:
            return None
        if len(text) > 500:
            text = text[:500]
        line = {"source": str(source or "unknown").strip(),
                "kind": str(kind or "").strip(),
                "text": text,
                "at": at if at is not None else time.time()}
        data = _load(path)
        data["lines"].append(line)
        data["lines"] = _prune(data["lines"], now=line["at"])
        _save(data, path)
        return dict(line)
    except Exception:
        return None


def lines(path=None, since=None):
    """The stream lines, oldest first — pruned to the window.
    ``since`` (epoch) keeps only lines after it. Never raises."""
    try:
        out = _prune(_load(path)["lines"])
        if since is not None:
            out = [l for l in out if float(l.get("at") or 0) > since]
        return out
    except Exception:
        return []


def content_words(text):
    """The content words of a line: lowercased words minus
    stopwords — nouns and verbs, not "the", "a", "is". Never
    raises."""
    try:
        words = _WORD_RE.findall((text or "").lower())
        return {w.strip("'") for w in words
                if w.strip("'") and w.strip("'") not in STOPWORDS}
    except Exception:
        return set()


def content_overlap(a, b):
    """How much of two texts is the same, by content words:
    Jaccard overlap, 0.0 (nothing shared) to 1.0 (identical).
    Empty on either side is 0.0 — nothing shared with nothing.
    Never raises."""
    try:
        wa = content_words(a)
        wb = content_words(b)
        if not wa or not wb:
            return 0.0
        return len(wa & wb) / len(wa | wb)
    except Exception:
        return 0.0


def is_repeat(text, last_spoken_text):
    """True when this line is the same observation Wren already
    spoke: content overlap over 70% with the last spoken
    observation. Repetition is prevented by content, not the
    clock. Never raises."""
    try:
        if not (text or "").strip():
            return False
        if not (last_spoken_text or "").strip():
            return False
        return content_overlap(text, last_spoken_text) > REPEAT_OVERLAP
    except Exception:
        return False


def _score_number(text):
    """A score/points number in the text, or None."""
    try:
        m = _SCORE_RE.search(text or "")
        return int(m.group(1)) if m else None
    except Exception:
        return None


def score_line(line, context=None, stream=None):
    """Is this stream line worth saying? The three cheap tests
    (§12.1), in order — newness, relevance, feeling. ``context``
    is {"people_names": [...], "topics": [...], "thread": str,
    "watched": [...]}. ``stream`` is the other lines to compare
    against (defaults to the lines in the file). Returns
    {"worthy": bool, "reasons": [plain words]}. Never raises."""
    try:
        line = line or {}
        text = (line.get("text") or "").strip()
        if not text:
            return {"worthy": False, "reasons": ["empty line"]}
        source = (line.get("source") or "").strip()
        context = context or {}
        others = list(stream) if stream is not None \
            else lines()
        at = float(line.get("at") or 0)
        # Only lines up to this one count as history — a newer
        # line is not something this line follows from.
        others = [l for l in others
                  if float(l.get("at") or 0) <= at and l is not line]
        # Lines from the same source, in order — the last one is
        # what this line is compared against for newness.
        same_source = [l for l in others
                       if (l.get("source") or "") == source]
        words = content_words(text)
        reasons = []
        new_pass = False
        # 1 — NEWNESS: meaningful change, not any change.
        if same_source:
            last_words = content_words(
                same_source[-1].get("text") or "")
            new_words = words - last_words
            if len(new_words) >= MIN_NEW_CONTENT_WORDS:
                new_pass = True
                reasons.append("new — %d new words about %s"
                               % (len(new_words),
                                  ", ".join(sorted(new_words)[:3])))
        else:
            new_pass = True
            reasons.append("first from this source")
        # 2 — RELEVANCE: does it connect to what she is doing
        # or cares about? The strongest signal: a thing that
        # connects to a live thread is worth saying even if it
        # is small. Relevance adds reasons, but it does not
        # rescue a same-scene line on its own — a name recurring
        # in an unchanged scene is not news.
        lowered = " " + text.lower() + " "
        for name in (context.get("people_names") or []):
            if name and (" " + str(name).lower() + " ") in lowered:
                reasons.append("names %s" % name)
                break
        thread_words = content_words(context.get("thread") or "")
        if thread_words and len(words & thread_words) >= 2:
            reasons.append("about what she is talking about now")
        for topic in (context.get("topics") or []):
            twords = content_words(topic)
            if twords and len(words & twords) >= 2:
                reasons.append("about an open topic: %s" % topic)
                break
        for watched in (context.get("watched") or []):
            if watched and str(watched).lower() in text.lower():
                reasons.append("something she asked Wren to watch")
                break
        # 3 — FEELING, via three computable proxies. A feeling
        # proxy firing DOES rescue a line newness called the
        # same scene — a break or a jump means the scene
        # changed, in a way that matters.
        feeling = False
        seen_words = set()
        for l in others:
            seen_words |= content_words(l.get("text") or "")
        fresh = words - seen_words
        if len(fresh) >= 2:
            feeling = True
            reasons.append("first time seeing %s"
                           % ", ".join(sorted(fresh)[:2]))
        score = _score_number(text)
        if score is not None and same_source:
            last_score = _score_number(
                same_source[-1].get("text") or "")
            if last_score is not None and \
                    score - last_score >= BIG_SCORE_JUMP:
                feeling = True
                reasons.append("score jumped by %d"
                               % (score - last_score))
        if any(m in lowered for m in _LOUD_MARKERS):
            feeling = True
            reasons.append("sudden loud noise")
        if any(m in lowered for m in _STOP_MARKERS):
            # A pattern break only counts when the stopped thing
            # was actually happening before — its words were
            # seen in earlier lines.
            if words & seen_words:
                feeling = True
                reasons.append("the thing that was happening stopped")
        if not new_pass and not feeling:
            # The same scene continuing: log it, do not score it.
            return {"worthy": False,
                    "reasons": ["same scene continuing"]}
        if not reasons:
            return {"worthy": False, "reasons": ["nothing new"]}
        return {"worthy": True, "reasons": reasons}
    except Exception:
        return {"worthy": False, "reasons": ["could not be judged"]}


def event_density(path=None, now=None, context=None):
    """How much is happening: scored-worthy events in the last
    10 minutes. Returns (count, level) — "quiet" (0-1),
    "lively" (2-4), "busy" (5+). Counting is free; the stream
    is the record. Never raises."""
    now = now if now is not None else time.time()
    try:
        recent = [l for l in lines(path)
                  if now - float(l.get("at") or 0)
                  <= DENSITY_WINDOW_SECONDS]
        count = 0
        for line in recent:
            if score_line(line, context=context,
                          stream=recent)["worthy"]:
                count += 1
        if count <= 1:
            return count, "quiet"
        if count <= 4:
            return count, "lively"
        return count, "busy"
    except Exception:
        return 0, "quiet"


def decide(candidate, ctx):
    """The three-way decide (§12.3): speak now / stay quiet /
    remember for later, per candidate, with the moment as an
    input. ``candidate`` is {"text", "topic", "worthy",
    "reasons", "return_condition" (optional dict or None)}.
    ``ctx`` is {"busy", "snoozed", "brushed_off", "repeat",
    "pause" (a real pause right now), "last_unprompted_at",
    "last_owner_activity_at", "last_scored_event_at"}.
    The response window (§12.2) is event-based, not a timer:
    after Wren speaks unprompted and gets no reply, it does
    not speak again until she responds or a new scored event
    arrives. Returns {"action", "reason"} — the reason is
    plain words, so "why didn't you say anything?" gets a
    true answer. Never raises."""
    try:
        candidate = candidate or {}
        ctx = ctx or {}
        if ctx.get("brushed_off"):
            return {"action": "quiet",
                    "reason": "brushed off before — never brought "
                              "up again"}
        if ctx.get("snoozed"):
            return {"action": "quiet",
                    "reason": "staying quiet for a while"}
        if not candidate.get("worthy"):
            reasons = candidate.get("reasons") or ["not worth saying"]
            return {"action": "quiet",
                    "reason": "not worth saying — %s" % reasons[0]}
        if ctx.get("repeat"):
            return {"action": "quiet",
                    "reason": "already said that"}
        if ctx.get("busy") or not ctx.get("pause"):
            if candidate.get("return_condition"):
                return {"action": "remember",
                        "reason": "worth saying, wrong moment — "
                                  "saved for later"}
            return {"action": "quiet",
                    "reason": "not a good moment right now"}
        # A real pause. The response window: speaking again
        # needs her to have responded since Wren last spoke
        # unprompted, or a new scored event since then — or
        # Wren never having spoken unprompted yet.
        last_spoke = ctx.get("last_unprompted_at")
        if last_spoke is not None:
            last_owner = ctx.get("last_owner_activity_at")
            last_event = ctx.get("last_scored_event_at")
            responded = (last_owner is not None
                         and float(last_owner) > float(last_spoke))
            new_event = (last_event is not None
                         and float(last_event) > float(last_spoke))
            if not responded and not new_event:
                return {"action": "quiet",
                        "reason": "she didn't answer the last one — "
                                  "waiting for something new"}
        return {"action": "speak",
                "reason": "worth saying, and the moment is right"}
    except Exception:
        return {"action": "quiet",
                "reason": "could not be decided"}
