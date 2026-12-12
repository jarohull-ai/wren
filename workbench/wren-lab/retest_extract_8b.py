"""Larger-model retest of the note extraction (Bunny's rule, 2026-11-09 ~02:46 CST).

Re-runs the EXACT Turn A extraction inputs (owner text + Wren's reply,
project 'Chicken coop for 6 hens') through the same extraction call —
same system prompt, same GBNF grammar, temperature 0, 256 max tokens,
single shot — but on the 8B brain instead of the 3B extraction brain.

The 3B run (overnight Turn A) produced two failures:
  1. No relevance filter: it wrote the Marisol test-story sentence onto
     the coop note as a DECISION, though it is not about the coop.
  2. Marker gluing: the stored NOTE line ended '...not a real fact
     about anyone. QUESTION: To answer a' — a truncated QUESTION
     marker glued inside the NOTE text.
If the 8B separates NOTE/QUESTION cleanly and outputs nothing for the
off-topic story, the failures are MODEL limits. If the 8B does the
same things, they are CODE (prompt/grammar/parser) problems.

READ-ONLY: writes nothing to the note or memory. Prints the raw
extraction output and the parsed updates.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tools import brain, note_extract, runner

OWNER = ("For a test, please remember this: in our test story, the "
         "gardener is called Marisol and she grows purple carrots. "
         "This is just a made-up test story, not a real fact about anyone.")
REPLY = ("To answer your question about how high the chicken coop should "
         "sit off the ground, I think it should be at least 3 to 4 feet "
         "off the ground. This height provides enough space for good air "
         "circulation and helps keep the coop dry, which is important for "
         "the hens' health. It also allows for easy cleaning and "
         "accessing the coop for maintenance.")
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
