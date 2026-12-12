"""Larger-model retest of the note extraction, Turn C inputs
(Bunny's rule, 2026-11-09 ~02:46 CST; ordered 2026-11-09 ~11:43 CST).

Re-runs the EXACT Turn C extraction inputs (owner text + Wren's
birdhouse prose reply, project 'Chicken coop for 6 hens')
through the same extraction call — same system prompt, same
GBNF grammar, temperature 0, 256 max tokens, single shot —
but on the 8B brain instead of the 3B extraction brain.

The 3B run (overnight Turn C) produced two failures:
  1. It wrote the owner's REQUEST ("Make me a blueprint for a
     birdhouse...") onto the coop note as a DECISION.
  2. Marker gluing, worst case yet: one stored line held
     "...out of wood. DONE: The project is finished. QUESTION:
     For the birdhouse, I would suggest the following design:
     - Base: 30 cm x 25 cm" — a false DONE: line inside a NOTE.
If the 8B separates lines cleanly and outputs nothing (or only
a QUESTION) for a request, the failures are MODEL limits. If
the 8B does the same things, they are CODE (prompt/grammar/
parser) problems.

READ-ONLY: writes nothing to the note or memory. Prints the raw
extraction output and the parsed updates.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tools import brain, note_extract, runner

OWNER = ("Make me a blueprint for a birdhouse, 30 centimetres "
         "wide, 25 deep and 40 tall, out of wood.")
REPLY = ("For the birdhouse, I would suggest the following design:\n"
         "\n"
         "- Base: 30 cm x 25 cm\n"
         "- Height: 40 cm\n"
         "- Sides: 30 cm x 40 cm (two sides)\n"
         "- Back: 25 cm x 40 cm\n"
         "- Front: 30 cm x 40 cm with a 10 cm x 10 cm hole for entry\n"
         "\n"
         "To build it, you would need:\n"
         "\n"
         "1. Four pieces of 30 cm x 40 cm wood for the sides, back, "
         "and front.\n"
         "2. One piece of 30 cm x 25 cm wood for the base.\n"
         "3. Wood for the roof (optional), such as a piece of 30 cm x "
         "15 cm cut in half lengthwise to form two sides for an "
         "angled roof.\n"
         "\n"
         "Nails or wood glue will be needed to assemble the pieces "
         "together. The front piece should have a hole cut out, "
         "roughly the size of the bird that you want to attract, for "
         "them to enter and exit the birdhouse. The roof can be left "
         "open or closed, depending on your preference and the needs "
         "of the birds.")
TITLE = "Chicken coop for 6 hens"

MODEL = Path(__file__).resolve().parent / "models" / \
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"

if __name__ == "__main__":
    user_text = note_extract.build_extraction_text(OWNER, REPLY, TITLE)
    ctx, _reserve = brain.BUDGETS["medium"]
    result = runner.generate_with_server(
        MODEL, user_text, ctx, 256, temperature=0.0,
        max_continuations=0,
        system_prompt=note_extract.EXTRACTION_SYSTEM_PROMPT,
        grammar=note_extract.NOTE_LINES_GRAMMAR)
    print("OK:", result.get("ok"), "| truncated:", result.get("truncated"))
    if not result.get("ok"):
        print("ERROR:", result.get("error"))
        raise SystemExit(1)
    raw = result.get("text") or ""
    print("--- RAW EXTRACTION OUTPUT (8B) ---")
    print(repr(raw))
    print(raw)
    print("--- PARSED UPDATES ---")
    for kind, text in note_extract.parse_extraction_output(
            raw, bool(result.get("truncated"))):
        print(f"{kind}: {text}")
    print("--- END ---")
