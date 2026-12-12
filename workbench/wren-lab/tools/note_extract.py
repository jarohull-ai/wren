"""Separate extraction pass for the project note (V10).

The main talk reply is NEVER told to emit NOTE: lines and NEVER
grammar-constrained: the small brain drops a format instruction
when it is busy answering (proven live twice), and a format
instruction in the main prompt taxes even large brains. So the
note is kept current by a SECOND, short call that runs AFTER the
reply is shown: it reads the owner's words + the reply and emits
only NOTE: / QUESTION: / DONE: lines (or nothing) under a GBNF
grammar, at temperature 0, on the extraction brain (the smallest
model that can actually follow the format — see
extraction_model; the 1B only as a fallback). The
grammar guarantees the SHAPE of its output; the grounding check
in tools/project_note.py still vets every line against the
owner's own words before anything is written, so the grammar
guarantees shape, never truth.

Never raises: any failure (no model, no server, bad output)
returns [] and the talk turn carries on — the note just does
not update that turn.

Pure Python, stdlib only. Genderless language throughout.
"""

from pathlib import Path

from tools import brain, project_note, runner

# GBNF for the extraction output: zero to three lines, each one a
# NOTE: / QUESTION: / DONE: line of at most 200 characters. Zero
# lines is a valid answer — it means the owner stated nothing
# new about the project, and the grammar must allow that, never
# force an invention. The schema is invisible to the model, so
# the extraction prompt describes the format too.
NOTE_LINES_GRAMMAR = (
    'root   ::= line{0,3}\n'
    'line   ::= ("NOTE: " text "\\n" | "QUESTION: " text "\\n" '
    '| "DONE: " text "\\n")\n'
    'text   ::= [^\\n]{1,200}\n'
)

EXTRACTION_SYSTEM_PROMPT = (
    "You read a short conversation and list only what the owner "
    "plainly decided or asked about THIS project. Output ONLY "
    "lines starting with NOTE: (a decision the owner stated), "
    "QUESTION: (an open question the owner asked), or DONE: (the "
    "owner said the project is finished). Copy the owner's "
    "wording. A request for something (make, build, draw, find) "
    "is NOT a decision — never restate a request as a NOTE. "
    "Wren's own suggestions and answers are NOT the owner's "
    "decisions — never write them down. Nothing about a "
    "different project or a different story counts — if it is "
    "not about this project, output nothing for it. Never write "
    "a line about the conversation itself (never 'the owner "
    "asked about...'). Never invent a decision, a question, or "
    "a number the owner did not give. If the owner stated "
    "nothing new about the project, output nothing.")

# The extraction prompt stays small enough for the smallest
# brain's context (the phone tier is 1536 tokens): the owner's
# words matter most, the reply is context for what was already
# said. The form is spelled out as RULES, never as an example
# line: the first version carried a shed example and the 1B
# copied it verbatim ("The shed will be painted blue.") instead
# of reading the real conversation — the grounding check dropped
# it, so nothing was written, but the extraction came back
# empty. A small brain copies what it sees; rules tell it what
# to do.
_MAX_OWNER_CHARS = 800
_MAX_REPLY_CHARS = 1200
_EXTRACTION_MAX_TOKENS = 256


def build_extraction_text(owner_text, reply_text, project_title=None):
    """The user text for the extraction call: the project, the
    owner's words, Wren's reply, and the form spelled out as
    rules. Long inputs are cut — the extractor only needs the
    decision content, not the whole conversation."""
    title = (project_title or "").strip() or "(no title given)"
    owner = (owner_text or "").strip()[:_MAX_OWNER_CHARS]
    reply = (reply_text or "").strip()[:_MAX_REPLY_CHARS]
    return (
        "Project: %s\n\n"
        "The owner just said:\n\"%s\"\n\n"
        "Wren replied:\n\"%s\"\n\n"
        "Now list what THIS owner stated about the project. "
        "Write each one as its own line starting with NOTE: "
        "for a decision the owner stated, QUESTION: for an open "
        "question the owner asked, or DONE: if the owner said "
        "the project is finished. Keep each line short — just "
        "the decision itself, under 20 words. Copy the owner's "
        "wording. A request is not a decision. Wren's "
        "suggestions are not the owner's decisions. Nothing "
        "about a different project or story counts. Never write "
        "a line about the conversation itself. If nothing was "
        "decided, asked, or finished, output nothing."
        % (title, owner, reply))


def extraction_model(models_dir=None):
    """The brain the extraction pass runs on: the SMALLEST model
    that can actually follow the format — the 1B (phone tier)
    copies the prompt's example, echoes the owner's text, and
    hallucinates DONE: lines, so it is only the fallback when
    nothing bigger is on disk. Walks the brain chain
    smallest-first, skipping the phone tier while a bigger model
    exists, and applies the same header + half-size checks as
    brain.route(). Returns {"key", "file", "path", "tier"} or
    None when no chat brain is on disk."""
    found = brain.scan_models(models_dir)
    ordered = list(reversed(brain.CHAINS["brain"]))
    for key, filename, size_gb, tier in ordered:
        if tier == "phone":
            continue
        entry = found.get(filename)
        if not entry:
            continue
        if not (entry.get("header") or {}).get("ok"):
            continue
        if entry.get("gb", 0) < size_gb * 0.5:
            continue
        return {"key": key, "file": filename,
                "path": entry["path"], "tier": tier}
    for key, filename, size_gb, tier in ordered:
        entry = found.get(filename)
        if not entry:
            continue
        if not (entry.get("header") or {}).get("ok"):
            continue
        if entry.get("gb", 0) < size_gb * 0.5:
            continue
        return {"key": key, "file": filename,
                "path": entry["path"], "tier": tier}
    return None


def _run_extraction(user_text, system_prompt, grammar, models_dir=None):
    """One constrained generation on the extraction brain (see
    extraction_model). Returns a runner-style dict. The server
    is always stopped after. Temperature 0, a strict single shot
    (no continuations — the output is at most three short
    lines), and the grammar constrains ONLY this call."""
    picked = extraction_model(models_dir)
    if picked is None:
        return {"ok": False,
                "error": "No brain model on disk for the note "
                         "extraction."}
    ctx, _reserve = brain.BUDGETS[picked["tier"]]
    # The guide runs here too (V28, item 9): steer on the
    # extraction prompt before the brain is called. No
    # injection — the call is grammar-constrained, temperature
    # 0, with a fixed system prompt, so the prompt must stay
    # exactly as built. The steering rides back on the result.
    _guide = {"tone": None, "swearing": None, "dearest": [],
              "inject": False, "inject_text": ""}
    try:
        from tools import self_guide as _guidemod
        _guide = _guidemod.steer(user_text)
    except Exception:
        pass
    out = runner.generate_with_server(
        Path(picked["path"]), user_text, ctx,
        _EXTRACTION_MAX_TOKENS, temperature=0.0,
        max_continuations=0, system_prompt=system_prompt,
        grammar=grammar)
    if isinstance(out, dict):
        out["guide"] = _guide
    return out


def parse_extraction_output(text, truncated=False):
    """Parse constrained extraction output into a list of
    (kind, text). Only lines matching the NOTE: / QUESTION: /
    DONE: shape count; anything else is dropped. When the
    generation was truncated, the last line may be cut
    mid-sentence — it is dropped unless the text ends with a
    newline (a complete line)."""
    lines = (text or "").splitlines()
    if truncated and lines and not (text or "").endswith("\n"):
        lines = lines[:-1]
    updates = []
    for line in lines:
        parsed = project_note.parse_note_line(line)
        if parsed:
            updates.append(parsed)
    return updates


def extract_updates(owner_text, reply_text, project_title=None,
                    models_dir=None, generate_fn=None):
    """The separate extraction pass. Reads the owner's words +
    the reply and returns [(kind, text)] for what the owner
    plainly stated about the current project — or [] when
    nothing was stated, or when anything fails. The caller
    grounds and writes the lines (see
    tools.project_note.write_note_updates); this function only
    reads. generate_fn(user_text, system_prompt, grammar) ->
    runner-style dict is a test hook only — the default runs
    the real constrained call on the smallest brain. Never
    raises."""
    try:
        if not (owner_text or "").strip():
            return []
        if not (reply_text or "").strip():
            return []
        user_text = build_extraction_text(owner_text, reply_text,
                                          project_title)
        if generate_fn is None:
            result = _run_extraction(user_text,
                                     EXTRACTION_SYSTEM_PROMPT,
                                     NOTE_LINES_GRAMMAR,
                                     models_dir)
        else:
            result = generate_fn(user_text, EXTRACTION_SYSTEM_PROMPT,
                                 NOTE_LINES_GRAMMAR)
        if not isinstance(result, dict) or not result.get("ok"):
            return []
        return parse_extraction_output(result.get("text") or "",
                                       bool(result.get("truncated")))
    except Exception:
        return []
