"""The write-and-test place (Bunny, Nov 14 ~04:36-04:37 CST).

A place where WREN writes whole programs and tests them like a
sandbox BEFORE actually doing stuff: write -> test -> fix ->
prove one clean run -> use for real. Not a typing box for the
owner — the editor is on this place, where Wren can actually
use it.

The loop, in plain words: Wren writes the whole program to
workbench/ (or projects/), runs it in the sandbox, reads the
result or the failure, fixes it and runs it again — and when
it gets ONE clean run the program is PROVEN, and only then may
Wren use it for real work.

No new switch: this rides on the existing workbench switch
(default ON) plus master, through the same
run_chat_script gate the plain "run workbench/x.py" door uses.
No caps: there is no fixed number of tries — Wren decides for
itself when enough is enough. What stops the loop instead: a
clean run (proven), the writer giving up (it returns nothing),
or the writer producing the exact same program again — each
attempt must actually change something, so an identical re-run
is refused plainly, never run silently. When Wren gives up it
says so plainly instead of looping silently.

The proven record lives in self/proven_programs.json — one
entry per program: whether it is proven, the sha256 of the
text that proved it, when it proved, and the hashes of the
versions that failed (the last 20, so an identical re-run is
caught even after a fix-and-revert). A program is proven only
while its text is unchanged — edit it and it is unproven
again until one clean run proves the new text. A fresh install
starts with nothing proven, which is right: a program is only
proven on the machine it actually ran clean on.

The sandbox is never weakened here: every test run goes
through tools/sandbox.py unchanged — network imports,
subprocess, eval, Wren's own code, absolute paths and climbs
are all still refused, and a program that tries them is
refused even inside the place.

Stdlib only. Never raises — a refused or failed step is a
dict, never a crash.
"""

import hashlib
import json
import re
from datetime import date
from pathlib import Path

from tools import safe_io

BASE = Path(__file__).resolve().parent.parent
FAILED_HASHES_KEPT = 20

_STOPWORDS = frozenset(
    "to the a an that my and for of in on with by it me please do "
    "does into from your our is are be will can you i this these "
    "those as at all any some".split())

_WRITE_RE = re.compile(
    r"\b(?:write|make)(?:\s+me)?(?:\s+and\s+test)?\s+a\s+"
    # V36 (doing test, Nov 18): the little words in between —
    # "write a little script", "write me a python script" —
    # are filler, not the thing. Up to two, lazy, so "write a
    # program to ..." still matches with none.
    r"(?:[A-Za-z]+\s+){0,2}?"
    r"(?:program|script)\s+"
    r"(?:called\s+(\S+?)\s+)?(?:to|that)\s+(.+?)\s*$",
    re.IGNORECASE | re.DOTALL)
_TEST_RE = re.compile(
    r"\b(?:test|prove|check)\s+(.+?)\s*$",
    re.IGNORECASE | re.DOTALL)
_PROVEN_RE = re.compile(
    r"\b(?:is|has)\s+(.+?)\s+(?:proven|been\s+proven)\b",
    re.IGNORECASE | re.DOTALL)
_TEST_TAIL_RE = re.compile(
    r"\s+and\s+test\s+it(?:\s+first)?\s*$", re.IGNORECASE)


def _root(base):
    """The tree root: the given base, else the live tree."""
    return Path(base).resolve() if base else BASE


def _today():
    """Today, local date — the same date the letters use."""
    return date.today().isoformat()


def _one_line(text, limit=160):
    """One line of plain words: single-spaced, capped."""
    out = " ".join(str(text or "").split())
    return out[:limit] if len(out) > limit else out


def _sha256(text):
    """The sha256 of the program text."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _slugify(text, max_len=48):
    """A file name from plain words: "sort my photos" ->
    "sort_photos". Stopwords drop out; anything that is not a
    letter or a digit becomes an underscore."""
    words = [w for w in re.sub(r"[^a-z0-9]+", " ", (text or "")
                               .lower()).split()
             if w not in _STOPWORDS]
    slug = "_".join(words)[:max_len].strip("_")
    return slug or "program"


def _proven_path(base):
    """The proven record for one tree."""
    return _root(base) / "self" / "proven_programs.json"


def _load_record(base=None):
    """The proven record as a dict: {ref: entry}. A missing or
    unreadable record is an empty one — never raises, never a
    crash, and a program with no entry is simply unproven."""
    try:
        data = json.loads(_proven_path(base).read_text(
            encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_record(record, base=None):
    """Save the proven record, atomically. A save failure never
    breaks the run — the worst it does is lose the record."""
    try:
        path = _proven_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write_json(path, record)
        return True
    except Exception:
        return False


def _resolve_write_path(ref, base=None):
    """The file a write target names, or (None, reason). The
    same folder rules as the sandbox: a .py file under
    workbench/ or projects/ only — never an absolute path, never
    a climb out, never workbench/downloads/, never Wren's own
    code, never a system path. A bare "sort.py" lands in
    workbench/."""
    from tools.sandbox import _is_absolute_or_climbing
    root = _root(base)
    ref = (ref or "").strip().replace("\\", "/")
    if not ref:
        return None, "no program was named."
    if _is_absolute_or_climbing(ref):
        return None, ("that program is outside the folders Wren "
                      "may write programs to — give me a path under "
                      "workbench/ or projects/.")
    parts = [p for p in ref.split("/") if p]
    if len(parts) == 1:
        parts = ["workbench", parts[0]]
    if parts[0] not in ("workbench", "projects"):
        return None, ("programs live under workbench/ or projects/ "
                      "— give me a path under one of those.")
    if parts[0] == "workbench" and len(parts) > 1 and \
            parts[1] == "downloads":
        return None, ("scripts in workbench/downloads run only "
                      "through the hash-verified runner — write "
                      "this program under workbench/ instead.")
    if not parts[-1].endswith(".py"):
        return None, ("only Python programs can be written here — "
                      "%r is not a .py file." % ref)
    try:
        path = root.joinpath(*parts).resolve()
    except Exception as e:
        return None, "that program path could not be read (%s)." % e
    try:
        from tools import permissions as _perm
        if _perm._is_system_path(str(path)):
            return None, ("system files are a no-touch zone — that "
                          "program never gets written.")
    except Exception:
        pass
    return path, ""


def _canonical_ref(path, base=None):
    """The record key for a program file: "workbench/x.py"."""
    try:
        return path.relative_to(_root(base)).as_posix()
    except Exception:
        return path.name


def write_program(ref, code, base=None):
    """Write a program to workbench/ (or projects/). Returns
    {"ok", "ref", "path"} or {"ok": False, "error"}. Writing a
    new version clears that program's proven status — the new
    text is unproven until one clean run proves it. Never
    raises."""
    try:
        path, reason = _resolve_write_path(ref, base=base)
        if path is None:
            return {"ok": False, "error": reason}
        if not (code or "").strip():
            return {"ok": False,
                    "error": "there is no program to write."}
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write(path, code)
        canon = _canonical_ref(path, base=base)
        record = _load_record(base)
        entry = record.get(canon) or {}
        entry["proven"] = False
        entry["proven_sha256"] = None
        entry["proven_at"] = None
        record[canon] = entry
        _save_record(record, base)
        return {"ok": True, "ref": canon, "path": str(path)}
    except Exception as e:
        return {"ok": False,
                "error": ("I could not write that program (%s)."
                          % e.__class__.__name__)}


def is_proven(ref, base=None):
    """(proven, entry): True only when the record says the
    program is proven AND its text is unchanged since — edit
    it and it is unproven again. Never raises."""
    try:
        from tools import sandbox as _sb
        root = _root(base)
        script, _reason = _sb.resolve_script(ref, base=root)
        if script is None:
            return False, None
        canon = _canonical_ref(script, base=root)
        record = _load_record(base)
        entry = record.get(canon)
        if not entry or not entry.get("proven"):
            return False, entry
        current = _sha256(script.read_text(encoding="utf-8"))
        if current != entry.get("proven_sha256"):
            return False, entry
        return True, entry
    except Exception:
        return False, None


def attempt_summary(ref, base=None):
    """The test history of a program as plain words, for the
    brain to read before it decides whether to keep trying or
    to give up: how many times it was tested, what the last
    run did, and whether it is proven. Never raises."""
    try:
        from tools import sandbox as _sb
        root = _root(base)
        script, _reason = _sb.resolve_script(ref, base=root)
        if script is None:
            return "There is no program called %s." % ref
        canon = _canonical_ref(script, base=root)
        entry = _load_record(base).get(canon)
        if not entry:
            return ("%s has not been tested yet — nothing is "
                    "proven." % canon)
        tries = entry.get("attempts", 0)
        if tries == 0:
            return ("%s has not been tested yet — nothing is "
                    "proven." % canon)
        last = entry.get("last_outcome") or "not tested"
        if entry.get("proven"):
            return ("%s is proven — it ran cleanly on %s, after "
                    "%d test(s)." % (canon, entry.get("proven_at"),
                                     tries))
        line = ("%s has been tested %d time(s); the last run %s — "
                "it is not proven yet."
                % (canon, tries, last))
        failure = entry.get("last_failure") or ""
        if failure:
            line += " The last failure was: %s" % _one_line(
                failure, 300)
        return line
    except Exception:
        return "I could not read the test history for %s." % ref


def test_program(ref, args=None, base=None, switches=None):
    """Test a program once, in the sandbox. Returns a dict:
    ok, proven, returncode, stdout, stderr, refused, report —
    the report is plain words the brain can read and fix from.
    A clean run proves the program and writes the record; a
    failed run records the failure and the hash, so the exact
    same program is refused a second test instead of being
    run again silently. Never raises."""
    try:
        from tools import sandbox as _sb
        from tools import workbench as _wb
        root = _root(base)
        script, reason = _sb.resolve_script(ref, base=root)
        if script is None:
            return {"ok": False, "ref": ref, "refused": reason,
                    "report": ("I could not test %s: %s"
                               % (ref, reason))}
        canon = _canonical_ref(script, base=root)
        try:
            text = script.read_text(encoding="utf-8")
        except OSError as e:
            return {"ok": False, "ref": canon,
                    "refused": ("that program could not be read "
                                "(%s)." % e),
                    "report": ("I could not test %s: it could not "
                               "be read." % canon)}
        digest = _sha256(text)
        record = _load_record(base)
        entry = record.get(canon) or {}
        if digest in (entry.get("failed_hashes") or []):
            return {"ok": False, "ref": canon,
                    "refused": ("that is the exact program I already "
                                "tested and it failed — change "
                                "something first, then test again."),
                    "report": ("I did not test %s again — that is "
                               "the exact program I already tested "
                               "and it failed. Change something "
                               "first." % canon)}
        result = _wb.run_chat_script(canon, switches=switches,
                                     base=root, args=args)
        entry["attempts"] = entry.get("attempts", 0) + 1
        entry["last_sha256"] = digest
        entry["last_tested"] = _today()
        if result.get("refused"):
            entry["last_outcome"] = "refused"
            entry["last_failure"] = result["refused"]
            record[canon] = entry
            _save_record(record, base)
            return {"ok": False, "ref": canon,
                    "refused": result["refused"],
                    "report": ("I could not test %s: %s"
                               % (canon, result["refused"]))}
        if result.get("error"):
            entry["last_outcome"] = "failed"
            entry["last_failure"] = str(result["error"])
            record[canon] = entry
            _save_record(record, base)
            return {"ok": False, "ref": canon,
                    "error": result["error"],
                    "report": ("Testing %s failed before it could "
                               "finish (%s)." % (canon,
                                                result["error"]))}
        code = result.get("returncode")
        out = (result.get("stdout") or "").strip()
        err = (result.get("stderr") or "").strip()
        if code == 0:
            entry["proven"] = True
            entry["proven_sha256"] = digest
            entry["proven_at"] = _today()
            entry["last_outcome"] = "clean"
            entry["last_failure"] = ""
            record[canon] = entry
            _save_record(record, base)
            report = ("%s ran cleanly — it is proven now, so I can "
                      "use it for real." % canon)
            if out:
                report += "\n%s" % out[:500]
            return {"ok": True, "ref": canon, "proven": True,
                    "returncode": 0, "stdout": out, "stderr": err,
                    "report": report}
        failure = err or out or ("exit code %s" % code)
        entry["last_outcome"] = "failed"
        entry["last_failure"] = _one_line(failure, 500)
        failed = list(entry.get("failed_hashes") or [])
        if digest not in failed:
            failed.append(digest)
        entry["failed_hashes"] = failed[-FAILED_HASHES_KEPT:]
        record[canon] = entry
        _save_record(record, base)
        return {"ok": False, "ref": canon, "proven": False,
                "returncode": code, "stdout": out, "stderr": err,
                "report": ("%s failed (exit code %s):\n%s\nFix it "
                           "and test again — it is not proven yet."
                           % (canon, code, failure[:500]))}
    except Exception as e:
        return {"ok": False, "ref": ref,
                "error": ("the test failed before it could run (%s)."
                          % e.__class__.__name__),
                "report": ("I could not test %s."
                           % (ref or "that program"))}


def _is_gate_refusal(reason):
    """True when a refusal is a gate, not something the writer
    can fix: master OFF, or the workbench
    switch OFF. A sandbox refusal (a blocked import, a path
    outside its folder) IS fixable — the writer can take the
    blocked thing out — so it is not a gate refusal."""
    low = (reason or "").lower()
    return ("master switch" in low or "private mode" in low
            or "workbench switch" in low)


def _extract_code(text):
    """The code in a brain reply: a fenced block when there is
    one, else the whole reply, stripped. Never raises."""
    try:
        text = (text or "").strip()
        if not text:
            return ""
        m = re.search(r"```(?:python|py)?\s*\n(.*?)\n?```", text,
                      re.DOTALL | re.IGNORECASE)
        if m:
            return m.group(1).strip()
        if text.startswith("```"):
            out = re.sub(r"^```[a-z]*\n?", "", text)
            out = re.sub(r"\n?```\s*$", "", out).strip()
            return out
        return text
    except Exception:
        return ""


def brain_writer(purpose, failure=None):
    """The production writer: the loaded brain writes ONE
    complete Python program for the purpose. Returns the code,
    or "" when the brain is blocked or unavailable — the
    caller gives up plainly, never guesses. The sandbox is the
    real protection: a bad writer output is refused before it
    ever runs, whatever wrote it. Never raises."""
    try:
        from tools import brain
        blocked = brain.switch_block()
        if blocked:
            return ""
        prompt = ("Write ONE complete Python program that %s. "
                  "Standard library only — no network, no running "
                  "other programs, no eval, no reading files "
                  "outside its own folder. Return only the code, "
                  "nothing else — no explanation, no markdown."
                  % purpose)
        if failure:
            prompt += (" The last version failed like this: %s. "
                       "Fix it — change something real, do not "
                       "return the same program."
                       % _one_line(str(failure), 300))
        g = brain.generate("chat", prompt, max_tokens=1200,
                           temperature=0.0)
        if not g.get("ok"):
            return ""
        return _extract_code(g.get("text") or "")
    except Exception:
        return ""


def run_place(ref, purpose, writer=None, switches=None,
              base=None, args=None):
    """The loop itself: write -> test -> fix -> test again,
    until ONE clean run proves the program. ``writer(purpose,
    failure)`` writes the program (the production writer is
    the loaded brain; tests pass a stub). No caps — there is
    no fixed number of tries. The loop stops on: a clean run
    (proven); the writer giving up (it returns nothing); the
    writer producing the exact same program again (each
    attempt must actually change something); a gate refusal
    (master OFF, workbench OFF — nothing the
    writer can fix); or the writer failing outright. Returns
    a dict with the outcome and a plain-words report. Never
    raises."""
    try:
        writer = writer or brain_writer
        failure = None
        last_code = None
        attempts = 0
        while True:
            try:
                code = writer(purpose, failure)
            except Exception as e:
                return {"ok": False, "outcome": "writer-error",
                        "ref": ref, "attempts": attempts,
                        "report": ("I could not write %s (%s) — "
                                   "nothing was written or run."
                                   % (ref, e.__class__.__name__))}
            if not (code or "").strip():
                return {"ok": False, "outcome": "gave-up",
                        "ref": ref, "attempts": attempts,
                        "report": ("I gave up on %s — I could not "
                                   "write a program for that, so "
                                   "nothing was tested and nothing "
                                   "is proven." % ref)}
            if last_code is not None and code == last_code:
                # V36 (doing test, Nov 18): name the reason the
                # last try stopped — when the sandbox refused
                # the program (a rule, not a bug in it), "not
                # proven" alone reads as failure. The program
                # is still written at ref, and the reason says
                # why the test box would not run it.
                _why = ""
                if failure:
                    _why = (" The last try stopped because %s"
                            % _one_line(failure, 200))
                return {"ok": False, "outcome": "unchanged",
                        "ref": ref, "attempts": attempts,
                        "report": ("I stopped on %s — the fix did "
                                   "not change the program, so "
                                   "testing the same thing again "
                                   "would prove nothing.%s It is not "
                                   "proven." % (ref, _why))}
            written = write_program(ref, code, base=base)
            if not written.get("ok"):
                return {"ok": False, "outcome": "write-failed",
                        "ref": ref, "attempts": attempts,
                        "report": written.get("error") or
                        ("I could not write %s." % ref)}
            result = test_program(ref, args=args, base=base,
                                  switches=switches)
            attempts += 1
            if result.get("proven"):
                return {"ok": True, "outcome": "proven",
                        "proven": True,
                        "ref": result["ref"], "attempts": attempts,
                        "report": ("I wrote %s and tested it %s — "
                                   "it ran cleanly, so it is proven "
                                   "now and I can use it for real."
                                   % (result["ref"],
                                      "once" if attempts == 1
                                      else "%d times" % attempts))}
            if result.get("refused"):
                if _is_gate_refusal(result["refused"]):
                    return {"ok": False, "outcome": "refused",
                            "ref": ref, "attempts": attempts,
                            "report": ("I could not test %s: %s"
                                       % (ref, result["refused"]))}
                if "already tested" in result["refused"]:
                    return {"ok": False, "outcome": "unchanged",
                            "ref": ref, "attempts": attempts,
                            "report": ("I stopped on %s — that is "
                                       "the exact program I already "
                                       "tested and it failed. Change "
                                       "something first." % ref)}
                failure = result["refused"]
                last_code = code
                continue
            failure = ((result.get("stderr") or "")
                       or (result.get("stdout") or "")
                       or ("it stopped with exit code %s"
                           % result.get("returncode")))
            last_code = code
    except Exception as e:
        return {"ok": False, "outcome": "error", "ref": ref,
                "report": ("The write-and-test place failed before "
                           "it could finish (%s)."
                           % e.__class__.__name__)}


def parse_step(text):
    """(ref, purpose) from a plan step: "Write and test a
    program that renames photos by date,
    workbench/rename_photos.py (tool: write_and_test)". The
    ref is the .py path named in the step; the purpose is the
    rest, without the tool suffix. Returns (None, "") when no
    program is named. Never raises."""
    try:
        from tools import workbench as _wb
        ref, _args = _wb.parse_script_ref(text or "")
        if not ref:
            return None, ""
        purpose = re.sub(r"\(tool:\s*write_and_test\)", " ",
                         text or "", flags=re.I)
        purpose = re.sub(re.escape(ref), " ", purpose)
        purpose = re.sub(
            r"^\s*(?:write\s+and\s+test|write|make|test|prove)\s+"
            r"(?:a\s+)?(?:program|script)\s+(?:that|to)?\s*",
            "", purpose, flags=re.I)
        purpose = " ".join(purpose.split()).strip(" ,.-")
        return ref, purpose
    except Exception:
        return None, ""


def parse_write_request(text):
    """(ref, purpose) from "write a program to ... / make a
    program that ... / write and test a program ...", or
    (None, None) when the turn is not one. The name comes from
    "called <name>" when given, else from the purpose words.
    Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        m = _WRITE_RE.search(stripped)
        if not m:
            return None, None
        if _pm.negated_before(stripped, m.start()):
            return None, None
        name = (m.group(1) or "").strip().strip(",")
        purpose = (m.group(2) or "").strip()
        purpose = _TEST_TAIL_RE.sub("", purpose).strip()
        purpose = " ".join(purpose.split()).strip(" ,.-")
        if not purpose:
            return None, None
        if name:
            slug = _slugify(name) if " " in name or not re.match(
                r"^[a-z0-9_]+$", name.lower()) else name.lower()
            slug = slug.rstrip(".py") if slug.endswith(".py") \
                else slug
            slug = re.sub(r"[^a-z0-9_]", "_", slug.lower()
                          ).strip("_") or "program"
        else:
            slug = _slugify(purpose)
        return "workbench/%s.py" % slug, purpose
    except Exception:
        return None, None


def parse_test_request(text):
    """("test"|"status", ref) from "test workbench/x.py" /
    "prove workbench/x.py" / "is workbench/x.py proven", or
    (None, None) when the turn is not one. Never raises."""
    try:
        from tools import workbench as _wb
        from tools import phrase_match as _pm
        low = " ".join((text or "").lower().split())
        if not low:
            return None, None
        ref, _args = _wb.parse_script_ref(text or "")
        if not ref:
            return None, None
        if "proven" in low:
            return "status", ref
        stripped = _pm.strip_politeness(text or "")
        m = _TEST_RE.search(stripped)
        if m:
            if _pm.negated_before(stripped, m.start()):
                return None, None
            return "test", ref
        return None, None
    except Exception:
        return None, None


def handle_chat_turn(text, switches=None, base=None, writer=None):
    """One write-and-test turn in chat (CLI + GUI talk paths).
    Returns the reply string, or None when the turn is not a
    write-and-test request. "Write a program to ..." runs the
    place loop (the brain writes, the sandbox tests, the
    failure goes back to the brain to fix, until one clean run
    proves it). "Test workbench/x.py" runs one test; "is
    workbench/x.py proven" says whether it is. Never raises —
    an unexpected failure falls through to the brain."""
    try:
        kind, ref = parse_test_request(text)
        if kind == "test":
            result = test_program(ref, base=base,
                                  switches=switches)
            return result.get("report") or (
                "I could not test %s." % ref)
        if kind == "status":
            proven, _entry = is_proven(ref, base=base)
            if proven:
                return ("%s is proven — it ran cleanly, so I can "
                        "use it for real." % ref)
            return ("%s is not proven yet. %s"
                    % (ref, attempt_summary(ref, base=base)))
        ref, purpose = parse_write_request(text)
        if ref is None:
            return None
        result = run_place(ref, purpose, writer=writer,
                           switches=switches, base=base)
        return result.get("report") or (
            "I could not write and test %s." % ref)
    except Exception:
        return None
