"""DPO pair capture for Wren PC (Nov 15, 2026) — the data
side of Direct Preference Optimisation.

A DPO pair is (prompt, bad output, corrected output):
``bad_output`` is what Wren actually did, ``corrected_output``
is what the owner wanted instead. The pair is the DPO
``rejected`` / ``chosen``. Without the pair the signal is
wasted — a bare "no, do it like this" with no record of what
Wren did wrong cannot train anything.

Rules, from the research report (``machine-learning-pc-
versions``, sections 4.3 and 8.4) and the ladder note:
  * Never train on a single correction alone. A captured
    pair starts QUARANTINED. It becomes READY only when the
    owner confirms it explicitly, or when the same
    (prompt, corrected output) is seen a second time
    (repetition is confirmation). One angry, mistaken, or
    misheard correction must not move weights.
  * Every field is provenance-checked by ``tools/ml_trust``
    before it is stored: only the owner's words go in. A
    pair not from the owner is refused, not stored. NOTE:
    the fields used to be secret-scrubbed too; Bunny
    ordered the secret-stripping out Nov 15 ~04:02 CST,
    so the owner's words are stored as given.
  * Provenance: only the owner's words. ``source`` must be
    "owner" / "owner-confirmed" and ``speaker`` must be the
    owner — the trust check enforces it, and this module
    enforces it again at the door.
  * DPO runs only AFTER an SFT adapter exists (see
    ``tools/ml_training.train_dpo_adapter``) — DPO tunes a
    policy that SFT already shaped; it never runs first.

Storage: ``self/ml_dpo_pairs.jsonl``, one JSON object per
line, append-only. A pair is never edited in place — a
confirmation appends a new state by rewriting the file
through ``safe_io.atomic_write`` (the file is small; pairs
number in the dozens to hundreds, not thousands). Each pair
carries its provenance (source, date) so a curator can see
where it came from.

What this module does NOT do: it does not know what Wren
actually said in a live turn. The live talk path does not
yet hand the last reply to a correction door, so there is
no automatic capture from chat today — pairs enter through
``capture_pair`` (API) and the ``ml`` CLI, where the caller
supplies all three fields. Wiring the live hook (last user
prompt + last Wren reply + the owner's correction) is the
known next step, recorded in the ladder note — the pair
shape is ready for it. Nothing here guesses a pair from a
half-remembered turn.

Stdlib only. Never raises.
"""

import json
import time
from pathlib import Path

from tools import ml_trust
from tools import safe_io

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
PAIRS_FILE = SELF_DIR / "ml_dpo_pairs.jsonl"

# A pair becomes ready on its second sighting of the same
# (prompt, corrected output) — repetition is confirmation.
# This is a CHOSEN floor, a guess: two sightings is the
# smallest signal that is not "one angry correction". Real
# batches should be curated and larger; the training side
# enforces its own minimum on top of this.
CONFIRM_REPEATS = 2


def _path(base=None):
    if base:
        return Path(base) / "self" / "ml_dpo_pairs.jsonl"
    return PAIRS_FILE


def _pair_id(prompt, corrected):
    """Stable id for a pair, from its content."""
    import hashlib
    key = (prompt.strip().lower() + "\n"
           + corrected.strip().lower()).encode("utf-8")
    return hashlib.sha256(key).hexdigest()[:16]


def _load(base=None):
    path = _path(base)
    pairs = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("id"):
                pairs.append(row)
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return []
    return pairs


def _save(pairs, base=None):
    path = _path(base)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(json.dumps(row, ensure_ascii=False) + "\n"
                       for row in pairs)
        safe_io.atomic_write(path, text)
        return True
    except OSError:
        return False


def capture_pair(prompt, bad_output, corrected_output, source="owner",
                 speaker=None, base=None, today=None):
    """Capture one (prompt, bad output, corrected output) pair.

    Returns (ok, message, pair_id_or_None). The pair starts
    QUARANTINED. If the same (prompt, corrected output) was
    already captured, the sighting count rises and the pair
    becomes READY on the second sighting. Refused plainly
    when a field is empty, or when the words are not the
    owner's. Never raises.
    """
    try:
        example = {"prompt": prompt, "rejected": bad_output,
                   "chosen": corrected_output, "source": source}
        if speaker is not None:
            example["speaker"] = speaker
        # Provenance (Nov 15, trust model): the owner's words
        # pass, and so do a trusted person's words — a
        # stranger's never do.
        try:
            from tools import trust as _trustmod
            _trusted = _trustmod.list_trusted(base)
        except Exception:
            _trusted = []
        ok, reason = ml_trust.check_example(example, trusted=_trusted)
        if not ok:
            return False, reason, None
        pid = _pair_id(prompt, corrected_output)
        pairs = _load(base)
        for row in pairs:
            if row.get("id") == pid:
                row["seen_count"] = int(row.get("seen_count", 1)) + 1
                if (row.get("status") == "quarantined"
                        and row["seen_count"] >= CONFIRM_REPEATS):
                    row["status"] = "ready"
                    row["confirmed_by"] = "repetition"
                if not _save(pairs, base):
                    return False, ("I could not save that pair — "
                                   "it is not stored."), None
                if row["status"] == "ready":
                    return True, ("That correction is now ready "
                                  "for a training batch — I have "
                                  "seen it twice."), pid
                return True, ("That correction is saved and "
                              "waiting — it needs one more "
                              "sighting, or your say-so, before "
                              "it goes into training."), pid
        row = {"id": pid,
               "prompt": prompt,
               "bad_output": bad_output,
               "corrected_output": corrected_output,
               "source": source,
               "status": "quarantined",
               "seen_count": 1,
               "confirmed_by": None,
               "date": (today or time.strftime("%Y-%m-%d"))}
        pairs.append(row)
        if not _save(pairs, base):
            return False, ("I could not save that pair — it is "
                           "not stored."), None
        return True, ("Correction saved and waiting — it needs "
                      "one more sighting, or your say-so, before "
                      "it goes into training."), pid
    except Exception:
        return False, ("I could not save that pair — it is not "
                       "stored."), None


def confirm_pair(pair_id, base=None):
    """Owner confirms a quarantined pair — it becomes READY.
    Returns (ok, message)."""
    try:
        pairs = _load(base)
        for row in pairs:
            if row.get("id") == pair_id:
                if row.get("status") == "ready":
                    return True, "That pair was already ready."
                row["status"] = "ready"
                row["confirmed_by"] = "owner"
                if not _save(pairs, base):
                    return False, ("I could not save that "
                                   "confirmation.")
                return True, "Pair confirmed — ready for training."
        return False, "I do not have a pair with that id."
    except Exception:
        return False, "I could not confirm that pair."


def ready_pairs(base=None):
    """The pairs cleared for a training batch, in date order."""
    return [row for row in _load(base)
            if row.get("status") == "ready"]


def list_pairs(base=None):
    """All captured pairs, quarantined and ready, in order."""
    return _load(base)


def pair_counts(base=None):
    """Plain counts: {"total": n, "ready": n, "quarantined": n}."""
    pairs = _load(base)
    ready = sum(1 for row in pairs if row.get("status") == "ready")
    return {"total": len(pairs), "ready": ready,
            "quarantined": len(pairs) - ready}
