"""The gate that keeps Noor's version separate from her GUI build.

Bunny's rule (Nov 12 ~20:28 CST): the Noor version is totally
separate from her GUI build, every time. Qualified the same
night (~20:29): pieces MAY cross over, but only one piece at a
time, decided together. This test enforces both halves:

- any Noor-channel code outside the allowlist fails the suite;
- an allowlisted piece (in tests/noor_crossover_approved.json,
  with the date Bunny decided it) passes.

What counts as channel code (the markers):
- a file tools/noor_*.py (the channel modules live there in
  Noor's tree: noor_channel, noor_report, ...);
- the strings "noor_channel" / "noor_report" in shipped code;
- a reference to the letter folder (self/noor) in shipped code
  outside the allowlisted letters module (the folders are data;
  the code that touches them is the marker);
- the CLI command `noor` in main.py;
- a GUI tab titled "Thinking" — the Thinking page is Noor's
  version only (Bunny, Nov 12 ~21:03: Wren's reasoning stays
  private from the app's other users).

The allowlisted letters module (tools/letters.py) is exempt
from the string checks: it is the one piece Bunny decided
crosses over, and its docstring names the gate. The scan
covers shipped code only (tools/, main.py, gui/) — never
tests/, never docs, never the letter files themselves. The
packaging step refuses any version while this test fails:
nothing versioned, packaged, or shipped until clean, with
this gate added to "clean".

Every example is invented — never real personal data.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

ALLOWLIST_PATH = BASE / "tests" / "noor_crossover_approved.json"


def load_allowlist(path=None):
    """The crossover allowlist: piece name -> Bunny's decision
    (with its date). A missing or broken file reads as empty —
    nothing crosses over on a broken list."""
    try:
        data = json.loads(Path(path or ALLOWLIST_PATH).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def scan_tree(root, allowlist):
    """Violations of the Noor-channel separation in one tree.
    root is the tree root (a Path); allowlist maps piece names
    to Bunny's decisions. Returns a list of violation strings
    (empty = clean). Works on a scratch tree as well as the
    real one, so the gate can test itself."""
    root = Path(root)
    allowlist = allowlist or {}
    letters_allowed = "letters" in allowlist
    violations = []

    tools_dir = root / "tools"
    if tools_dir.is_dir():
        for p in sorted(tools_dir.glob("noor_*.py")):
            violations.append(
                "channel file present: %s" % p.name)

    code_files = []
    for d in (tools_dir, root / "gui"):
        if d.is_dir():
            code_files += [p for p in d.rglob("*.py")
                           if "__pycache__" not in p.parts]
    main_py = root / "main.py"
    if main_py.is_file():
        code_files.append(main_py)

    for p in code_files:
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        rel = str(p.relative_to(root))
        is_letters_module = (rel == "tools/letters.py")
        if ("noor_channel" in text or "noor_report" in text) \
                and not is_letters_module:
            violations.append(
                "%s: channel marker (noor_channel / noor_report)"
                % rel)
        if "self/noor" in text:
            if not (is_letters_module and letters_allowed):
                violations.append(
                    "%s: letter-folder reference outside the "
                    "allowlisted letters piece" % rel)
        if rel == "main.py" and (
                'add_parser("noor")' in text
                or "add_parser('noor')" in text):
            violations.append(
                "main.py: the `noor` CLI command is not in her "
                "tree")
        if rel == "gui/app.py" and '_tab("Thinking")' in text:
            violations.append(
                "gui/app.py: the Thinking page is Noor's version "
                "only")

    return violations


def _scratch(tmp_path, files):
    """A minimal tree under tmp_path: {relative path: text}."""
    root = tmp_path / "tree"
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return root


def test_gate_passes_on_the_real_tree():
    allowlist = load_allowlist()
    assert scan_tree(BASE, allowlist) == []


def test_allowlist_has_the_letters_entry():
    allowlist = load_allowlist()
    assert "letters" in allowlist
    assert "2026-11-12" in str(allowlist["letters"])


def test_gate_fails_on_a_fake_channel_file(tmp_path):
    root = _scratch(tmp_path, {
        "tools/noor_channel.py": "# fake channel code\n",
        "main.py": "",
        "gui/app.py": "",
    })
    violations = scan_tree(root, load_allowlist())
    assert any("noor_channel.py" in v for v in violations)


def test_gate_fails_on_a_banned_string(tmp_path):
    root = _scratch(tmp_path, {
        "tools/something.py": "from tools import noor_channel\n",
        "main.py": "",
        "gui/app.py": "",
    })
    violations = scan_tree(root, load_allowlist())
    assert any("something.py" in v for v in violations)


def test_gate_fails_when_letters_is_not_allowlisted(tmp_path):
    root = _scratch(tmp_path, {
        "tools/letters.py": "LETTERS = Path('self/noor')\n",
        "main.py": "",
        "gui/app.py": "",
    })
    violations = scan_tree(root, {})
    assert any("letters.py" in v for v in violations)


def test_gate_allows_the_letters_piece_when_allowlisted(tmp_path):
    root = _scratch(tmp_path, {
        "tools/letters.py": "LETTERS = Path('self/noor')\n",
        "main.py": "",
        "gui/app.py": "",
    })
    assert scan_tree(root, {"letters": "2026-11-12"}) == []


def test_gate_fails_on_a_thinking_tab(tmp_path):
    root = _scratch(tmp_path, {
        "tools/letters.py": "",
        "main.py": "",
        "gui/app.py": "self._tab(\"Thinking\")\n",
    })
    violations = scan_tree(root, load_allowlist())
    assert any("Thinking" in v for v in violations)


def test_gate_fails_on_the_noor_cli_command(tmp_path):
    root = _scratch(tmp_path, {
        "tools/letters.py": "",
        "main.py": "sub.add_parser(\"noor\")\n",
        "gui/app.py": "",
    })
    violations = scan_tree(root, load_allowlist())
    assert any("noor" in v for v in violations)
