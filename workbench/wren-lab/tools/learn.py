"""Learn-new-things for the Helper (Phase 8).

The Helper learns a new tool because it wants to, not because it was
told to — and only with explicit say-so for THAT exact tool.

SAY-SO GATE (hard):
- The Helper NEVER installs anything on its own. Never downloads
  without say-so. Never claims to know a tool it has not checked.
- Flow: propose the tool (name, what it does, why it fits, what
  installing it needs) -> wait for explicit say-so for that exact
  tool -> only then learn it (read its local docs / --help, run a
  smoke check if the tool is present) -> record the skill.
- The say-so is recorded in the skill record:
  {"by": "owner", "date": "YYYY-MM-DD", "tool": "<exact tool>"}.
- If the tool cannot be learned (not installed, docs missing, smoke
  check fails), the Helper says plainly what is missing and records
  status "failed" with the reason.

Catalog: free/open tools only, from the local docs
(research/TOOL_DOWNLOADS.md + TOOLS.md). Never paid, never a cloud
service that takes private data. Paid/proprietary tools (VASP,
Gaussian, Fusion 360, SolidWorks, AutoCAD, Burp Suite Professional,
Nessus, OpenEye) are refused outright, not proposed.

Pure Python, stdlib only. This module makes NO network calls itself;
it only READS local docs and runs --help / import checks on tools
already present on this machine.
Genderless language throughout.
"""

import importlib
import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from tools.curiosity import append_memory_row

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
SKILLS_FILE = SELF_DIR / "skills.json"
TOOL_DOWNLOADS = BASE / "research" / "TOOL_DOWNLOADS.md"
TOOLS_MD = BASE / "TOOLS.md"

SKILL_STATUSES = ("proposed", "learning", "learned", "failed")

# Free/open local tools only. "topics" are the words the Helper
# matches a learning request against. "check" says how to verify the
# tool is really here: ("binary", "<name>") runs `<name> --help`,
# ("import", "<module>") imports a Python module. "install_needs"
# is what installing would need — stated in the proposal, never done
# here. No entry here is paid, and none is a cloud service.
CATALOG = [
    {
        "tool": "RDKit",
        "topics": ["chemistry", "cheminformatics", "smiles", "molecule",
                   "fingerprint", "descriptor"],
        "what": "Cheminformatics: SMILES/SMARTS, fingerprints, descriptors, conformers.",
        "why": "The default open-source chemistry toolkit for molecule work.",
        "license": "BSD-3-Clause",
        "install_needs": "pip install rdkit (or conda-forge); hundreds of MB with dependencies.",
        "check": ("import", "rdkit"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "Open Babel",
        "topics": ["chemistry", "format conversion", "obabel", "3d generation",
                   "molecule format"],
        "what": "File-format conversion, 3D generation, descriptors; 110+ formats.",
        "why": "Converts between molecule file formats the starter tools cannot read.",
        "license": "GPL-2.0",
        "install_needs": "Install the obabel CLI; light to medium download.",
        "check": ("binary", "obabel"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "PySCF",
        "topics": ["quantum chemistry", "dft", "hartree-fock", "coupled cluster",
                   "electronic structure"],
        "what": "Quantum chemistry in Python: HF, DFT, MP2, CCSD(T), CASSCF.",
        "why": "Open quantum chemistry for real electronic-structure calculations.",
        "license": "Apache-2.0",
        "install_needs": "pip install pyscf; medium to heavy, calculations are batch jobs.",
        "check": ("import", "pyscf"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "Psi4",
        "topics": ["quantum chemistry", "ab initio", "nmr", "properties"],
        "what": "Ab initio quantum chemistry, strong properties and NMR.",
        "why": "Open ab initio calculations with good property support.",
        "license": "LGPL-3",
        "install_needs": "conda-forge install; medium to heavy, batch jobs.",
        "check": ("import", "psi4"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "ASE",
        "topics": ["atomistic simulation", "materials", "molecular dynamics",
                   "optimisation", "neb", "structure optimisation"],
        "what": "Atomistic simulation: structure optimisation, MD, NEB, calculator interfaces.",
        "why": "The open glue layer for atomistic simulation work.",
        "license": "Open (see TOOLS.md)",
        "install_needs": "pip install ase; light to medium Python library.",
        "check": ("import", "ase"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "pymatgen",
        "topics": ["materials", "crystal", "phase diagram", "pourbaix",
                   "diffraction", "symmetry"],
        "what": "Materials analysis: structures, symmetry, phase/Pourbaix diagrams, diffraction.",
        "why": "The open standard for materials-structure analysis.",
        "license": "MIT",
        "install_needs": "pip install pymatgen (pin a version — its API moves).",
        "check": ("import", "pymatgen"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "FreeCAD",
        "topics": ["cad", "3d design", "parametric", "fem", "step", "stl",
                   "mechanical design"],
        "what": "Parametric 3D CAD, FEM/BIM, STEP/IGES/STL export, Python API.",
        "why": "The open parametric CAD program for real mechanical design.",
        "license": "LGPL-2.1-or-later",
        "install_needs": "Desktop app install; medium to heavy, hundreds of MB.",
        "check": ("binary", "freecad"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "OpenSCAD",
        "topics": ["cad", "code-driven cad", "3d design", "parametric design"],
        "what": "Programmatic, code-driven 3D CAD — the design is a script.",
        "why": "Best when the design is a script, not clicks.",
        "license": "GPL",
        "install_needs": "Desktop app install; light to medium.",
        "check": ("binary", "openscad"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "KiCad",
        "topics": ["pcb", "schematic", "circuit board", "eda", "electronics layout"],
        "what": "Schematic capture + PCB layout, DRC, BOM. The open EDA standard.",
        "why": "The open way to design a real circuit board.",
        "license": "GPL",
        "install_needs": "Desktop app install; medium to heavy.",
        "check": ("binary", "kicad"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "ngspice",
        "topics": ["circuit simulation", "spice", "electronics simulation"],
        "what": "Open circuit simulator, pairs with KiCad.",
        "why": "Simulates a circuit before it is built.",
        "license": "Open",
        "install_needs": "Install ngspice; light to medium.",
        "check": ("binary", "ngspice"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "nmap",
        "topics": ["network discovery", "port scan", "security scan",
                   "host discovery"],
        "what": "Host/port/service discovery on a lab network.",
        "why": "First tool on any authorized engagement, lab-only.",
        "license": "Open",
        "install_needs": "Install nmap; light. Lab systems only, with written permission.",
        "check": ("binary", "nmap"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "Wireshark",
        "topics": ["packet capture", "network analysis", "traffic analysis"],
        "what": "Packet capture and analysis, on own traffic only.",
        "why": "Sees what is actually on the wire in a lab.",
        "license": "Open",
        "install_needs": "Install Wireshark; light to medium. Own traffic only.",
        "check": ("binary", "wireshark"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "Ollama",
        "topics": ["local model server", "model server", "llm server"],
        "what": "Local model server on localhost :11434, OpenAI-compatible API.",
        "why": "Runs local models behind one simple server, no cloud.",
        "license": "Free/open",
        "install_needs": "Install Ollama; medium. Localhost only, never auto-started.",
        "check": ("binary", "ollama"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "PyBullet",
        "topics": ["robot simulation", "physics simulation", "robot sim"],
        "what": "Bullet Physics in Python for quick robot simulations.",
        "why": "Lightweight open robot physics for small simulations.",
        "license": "Open",
        "install_needs": "pip install pybullet; light to medium.",
        "check": ("import", "pybullet"),
        "docs": "TOOLS.md, research/TOOL_DOWNLOADS.md",
    },
    {
        "tool": "starter-chemistry",
        "topics": ["molar mass", "ph", "element lookup", "basic chemistry"],
        "what": "The Helper's own built-in rule tools: molar mass, element lookup, pH.",
        "why": "Already here, no download — the first step before any heavy tool.",
        "license": "Built in (stdlib only)",
        "install_needs": "Nothing — already here.",
        "check": ("import", "tools.chemistry"),
        "docs": "TOOLS.md",
    },
    {
        "tool": "starter-physics",
        "topics": ["projectile", "energy", "pendulum", "ideal gas",
                   "beam deflection", "basic physics"],
        "what": "The Helper's own built-in rule tools: projectile, energy, pendulum, gas, beam.",
        "why": "Already here, no download — the first step before any simulator.",
        "license": "Built in (stdlib + numpy/scipy/sympy)",
        "install_needs": "Nothing — already here.",
        "check": ("import", "tools.physics"),
        "docs": "TOOLS.md",
    },
    {
        "tool": "starter-engineering",
        "topics": ["ohms law", "resistor", "gear ratio", "basic engineering",
                   "power calculation"],
        "what": "The Helper's own built-in rule tools: Ohm's law, power, gears, resistors.",
        "why": "Already here, no download — the first step before any CAD program.",
        "license": "Built in (stdlib only)",
        "install_needs": "Nothing — already here.",
        "check": ("import", "tools.engineering"),
        "docs": "TOOLS.md",
    },
]

# V36, Nov 18: the catalog's install notes used to say bare
# "pip install X" — that installs into the system Python and
# Wren (which runs from its own .venv) still cannot see the
# package. Rewrite them to the venv command for this machine,
# keeping the rest of each note (size, pin warning) as-is.
from tools import venv_pip as _venv_pip

for _entry in CATALOG:
    _needs = _entry.get("install_needs") or ""
    _m = re.match(r"^pip install (\S+)(.*)$", _needs)
    if _m:
        _entry["install_needs"] = (
            _venv_pip.venv_pip_command(_m.group(1)) + _m.group(2))
del _entry, _needs, _m

# Paid or proprietary tools — never proposed, never learned.
# A learning request that matches one of these is refused plainly.
EXCLUDED_TOOLS = {
    "vasp": "VASP is licensed, not free — not a default, and never proposed.",
    "gaussian": "Gaussian is commercial — not a default, and never proposed.",
    "orca": "ORCA is a commercial/free mix — not used as a default.",
    "fusion 360": "Fusion 360 is proprietary CAD — not a default.",
    "solidworks": "SolidWorks is proprietary CAD — not a default.",
    "autocad": "AutoCAD is proprietary CAD — not a default.",
    "burp suite professional": "Burp Suite Professional is paid — the free Community tier is the default.",
    "burp professional": "Burp Suite Professional is paid — the free Community tier is the default.",
    "nessus": "Nessus Expert is paid — not a default.",
    "openeye": "OpenEye toolkits need a licence key — not a default.",
}


def _today(today=None):
    if today is None:
        return date.today().isoformat()
    return str(today)


def _load_json(path, default):
    path = Path(path)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, OSError):
        # A corrupt or unreadable file is kept aside, one plain
        # line says so, and the caller starts empty — never a
        # crash, never silent loss.
        try:
            from tools import safe_io

            kept = safe_io.quarantine_corrupt(path)
            print(safe_io.corrupt_note(path, kept))
        except Exception:
            print("I could not read %s, so I am starting from an "
                  "empty one." % path)
        return default
    if not isinstance(data, dict):
        return default
    return data


def _save_json(path, data):
    from tools import safe_io

    try:
        safe_io.atomic_write_json(path, data)
    except OSError as e:
        print("I could not save %s (%s) — the previous file is "
              "unchanged, nothing was lost." % (path, e))
        raise


def load_skills(path=None):
    data = _load_json(path or SKILLS_FILE, {"skills": []})
    rows = data.get("skills", [])
    return [r for r in rows if isinstance(r, dict)] \
        if isinstance(rows, list) else []


def save_skills(rows, path=None):
    _save_json(path or SKILLS_FILE, {"skills": list(rows)})


def _next_id(rows):
    return max((r.get("id", 0) for r in rows), default=0) + 1


def _norm(text):
    return " ".join(str(text).strip().lower().split())


def _phrase_in(phrase, text):
    """Word-boundary match of a phrase inside normalized text.
    "eda" must not match inside "predators" (2026-11-08: that
    substring match proposed KiCad for chicken wire); a
    multi-word keyword ("quantum chemistry") still matches as
    a phrase, and a short keyword ("ph", "cad") only matches
    as its own word."""
    phrase = (phrase or "").strip()
    if not phrase:
        return False
    return re.search(r"\b" + re.escape(phrase) + r"\b", text) is not None


def find_tool(topic, catalog=None):
    """Find a free tool for a topic from the local catalog.

    Returns the catalog entry, or None when no free local tool fits.
    A topic matching a paid/proprietary tool returns None too — the
    refusal reason lives in refusal_reason().
    """
    words = _norm(topic)
    best = None
    best_score = 0
    for entry in (catalog if catalog is not None else CATALOG):
        score = 0
        # An exact tool-name mention wins outright.
        if _phrase_in(_norm(entry["tool"]), words):
            score = 100
        else:
            for keyword in entry.get("topics", []):
                # Longest matching keyword wins: "quantum chemistry"
                # must match PySCF's "quantum chemistry", not RDKit's
                # bare "chemistry" substring.
                if keyword and _phrase_in(keyword, words):
                    score = max(score, len(keyword))
        if score > best_score:
            best, best_score = entry, score
    return best


def refusal_reason(topic):
    """Plain reason when a topic names a paid/proprietary tool, else None."""
    words = _norm(topic)
    for name, reason in EXCLUDED_TOOLS.items():
        if _phrase_in(name, words):
            return reason
    return None


def _docs_mention(tool):
    """True when the local docs mention this tool by name.

    Names are matched with hyphens treated as spaces, so the
    catalog's "starter-physics" matches TOOLS.md's "Starter physics".
    """
    wanted = _norm(tool).replace("-", " ")
    for path in (TOOLS_MD, TOOL_DOWNLOADS):
        try:
            text = Path(path).read_text().lower()
        except OSError:
            continue
        if wanted in _norm(text).replace("-", " "):
            return True
    return False


def _smoke_check(entry):
    """Check whether the tool is really present and responds.

    ("binary", name): runs `name --help` (no install, no download).
    ("import", module): imports the Python module.
    Returns (ok, detail).
    """
    kind, target = entry["check"]
    if kind == "binary":
        exe = shutil.which(target)
        if not exe:
            return False, "%s is not installed here (no %s on PATH)." % (
                entry["tool"], target)
        try:
            proc = subprocess.run(
                [exe, "--help"], capture_output=True, text=True, timeout=30)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return False, "%s did not answer --help: %s" % (entry["tool"], exc)
        if proc.returncode not in (0, 1, 2):
            return False, "%s --help exited %d." % (entry["tool"], proc.returncode)
        return True, "%s --help answered." % entry["tool"]
    if kind == "import":
        try:
            importlib.import_module(target)
        except Exception as exc:  # noqa: BLE001 — any import failure is a plain no
            return False, "%s is not installed here (cannot import %s: %s)." % (
                entry["tool"], target, exc)
        return True, "%s imports cleanly." % entry["tool"]
    return False, "No smoke check defined for %s." % entry["tool"]


def propose(topic, today=None, catalog=None, skills_path=None):
    """Propose a free tool for a topic. Proposes only — installs nothing,
    learns nothing, records the skill as status "proposed" (say_so null).

    Returns a dict: {"ok", "tool", "what", "why", "license",
    "install_needs", "message"} — or {"ok": False, "message": ...}
    when no free tool fits or the topic names a paid tool.
    """
    day = _today(today)
    excluded = refusal_reason(topic)
    if excluded:
        return {"ok": False, "tool": None, "message": excluded}
    entry = find_tool(topic, catalog=catalog)
    if entry is None:
        return {
            "ok": False,
            "tool": None,
            "message": (
                "I do not know a free, local tool for %r. I will not guess "
                "one or suggest a paid or cloud tool." % str(topic).strip()
            ),
        }
    rows = load_skills(skills_path)
    norm = _norm(topic)
    existing = next(
        (r for r in rows
         if _norm(r.get("topic", "")) == norm
         and r.get("tool") == entry["tool"]
         and r.get("status") == "proposed"),
        None)
    if existing is None:
        rows.append({
            "id": _next_id(rows),
            "topic": str(topic).strip(),
            "tool": entry["tool"],
            "steps": [],
            "confidence": 70,
            "provenance": entry["docs"],
            "say_so": None,
            "status": "proposed",
            "created": day,
        })
        save_skills(rows, skills_path)
    return {
        "ok": True,
        "tool": entry["tool"],
        "what": entry["what"],
        "why": entry["why"],
        "license": entry["license"],
        "install_needs": entry["install_needs"],
        "message": (
            "I can learn %s for %r: %s It is %s. Installing it would need: "
            "%s Say the word for this exact tool and I will learn it — "
            "I will not install anything until you do."
            % (entry["tool"], str(topic).strip(), entry["what"],
               entry["license"], entry["install_needs"])
        ),
    }


def learn(topic, say_so=None, today=None, catalog=None, skills_path=None,
          memories_path=None):
    """Learn a tool for a topic — ONLY with explicit say-so.

    say_so must be a dict {"by": "owner", "date": "YYYY-MM-DD",
    "tool": "<exact tool name>"} naming the exact tool being learned.
    Without say-so (or with say-so for a different tool), this only
    proposes — nothing is installed, learned, or recorded as learned.

    With say-so: reads the local docs, runs a smoke check if the tool
    is present, and records the skill. On success the skill is
    "learned" with steps, confidence 70, and a procedural memory row
    (confidence 70, source "learn:<topic>") is stored. On failure the
    skill is "failed" with the plain reason — never claimed as known.

    Returns a dict: {"ok", "status", "tool", "message", ...}.
    """
    day = _today(today)
    if not say_so:
        proposal = propose(topic, today=day, catalog=catalog,
                           skills_path=skills_path)
        if proposal.get("ok"):
            return {
                "ok": False,
                "status": "proposed",
                "tool": proposal.get("tool"),
                "message": proposal["message"] + (
                    " I have not learned it — I need your say-so for this "
                    "exact tool first."),
            }
        return {
            "ok": False,
            "status": "failed",
            "tool": None,
            "message": proposal["message"],
        }
    if not isinstance(say_so, dict) or say_so.get("by") != "owner":
        return {"ok": False, "status": "proposed", "tool": None,
                "message": "Say-so must come from the owner, naming the exact tool."}
    excluded = refusal_reason(topic)
    if excluded:
        return {"ok": False, "status": "failed", "tool": None, "message": excluded}
    entry = find_tool(topic, catalog=catalog)
    if entry is None:
        return {
            "ok": False,
            "status": "failed",
            "tool": None,
            "message": (
                "I do not know a free, local tool for %r, so there is "
                "nothing to learn." % str(topic).strip()),
        }
    if _norm(say_so.get("tool", "")) != _norm(entry["tool"]):
        return {
            "ok": False,
            "status": "proposed",
            "tool": entry["tool"],
            "message": (
                "Your say-so names %r, but the tool for this topic is %r. "
                "Say-so has to name that exact tool — I have not learned "
                "anything." % (say_so.get("tool"), entry["tool"])),
        }
    say_so_record = {
        "by": "owner",
        "date": str(say_so.get("date") or day),
        "tool": entry["tool"],
    }
    rows = load_skills(skills_path)
    norm = _norm(topic)
    row = next(
        (r for r in rows
         if _norm(r.get("topic", "")) == norm
         and r.get("tool") == entry["tool"]),
        None)
    if row is None:
        row = {
            "id": _next_id(rows),
            "topic": str(topic).strip(),
            "tool": entry["tool"],
            "steps": [],
            "confidence": 70,
            "provenance": entry["docs"],
            "say_so": say_so_record,
            "status": "learning",
            "created": day,
        }
        rows.append(row)
    else:
        row["say_so"] = say_so_record
        row["status"] = "learning"
    save_skills(rows, skills_path)

    # Learn it: local docs first, then a smoke check on what is present.
    if not _docs_mention(entry["tool"]):
        reason = ("The local docs do not mention %s, so I have nothing "
                  "to learn it from." % entry["tool"])
        row["status"] = "failed"
        save_skills(rows, skills_path)
        return {"ok": False, "status": "failed", "tool": entry["tool"],
                "message": reason, "reason": reason}
    ok, detail = _smoke_check(entry)
    if not ok:
        row["status"] = "failed"
        save_skills(rows, skills_path)
        return {"ok": False, "status": "failed", "tool": entry["tool"],
                "message": detail, "reason": detail}
    steps = [
        "Read the local docs for %s (%s)." % (entry["tool"], entry["docs"]),
        "Smoke check passed: %s" % detail,
        "Use: %s" % entry["what"],
    ]
    row["steps"] = steps
    row["status"] = "learned"
    save_skills(rows, skills_path)
    memory_row = append_memory_row(
        kind="procedural",
        text="How to use %s for %s: %s" % (
            entry["tool"], str(topic).strip(), " ".join(steps)),
        importance=60,
        confidence=70,
        source="learn:%s" % str(topic).strip(),
        topic=str(topic).strip(),
        today=day,
        memories_path=memories_path,
    )
    return {
        "ok": True,
        "status": "learned",
        "tool": entry["tool"],
        "message": (
            "Learned %s for %r. %s" % (entry["tool"], str(topic).strip(), detail)),
        "steps": steps,
        "memory_row_id": memory_row["id"],
    }


# ------------------------------------------------- online sources (V5)
# The same say-so gate, extended from fixed local tools to ONLINE
# SOURCES. A source is a place research may prefer — a search
# engine or a free research site — never a place private data
# goes. Nothing here auto-trusts: a source is "proposed" until
# the owner says yes to THAT exact source, and only then is it
# "approved" and used by research. A source that is never
# approved is never used. Rejecting removes it outright.
#
# Seeded catalog (researched 2026-11-08, all verified reachable
# from this sandbox with a plain fetch, all free, none needing
# an API key or an account):
# - DuckDuckGo Lite: general web search, no key.
# - Wikipedia: general knowledge / encyclopedia, no key.
# - arXiv: physics, maths, computer science, quantitative
#   biology and statistics papers/preprints, no key.
# - PubMed: medicine / biomedical / clinical papers, no key.
# The seeds are PROPOSED, not trusted — approving one is still
# the owner's explicit choice, exactly like any other source.
# They live in memory only until the owner approves, rejects,
# or proposes one, at which point the file is written.

SOURCES_FILE = SELF_DIR / "sources.json"

SEEDED_SOURCES = [
    {"name": "DuckDuckGo Lite",
     "url": "https://lite.duckduckgo.com/lite/",
     "covers": "general web search, any topic",
     "added_date": "2026-11-08",
     "added_by": "seeded catalog",
     "status": "proposed",
     "say_so": None},
    {"name": "Wikipedia",
     "url": "https://en.wikipedia.org/",
     "covers": "general knowledge, encyclopedia, history, science background",
     "added_date": "2026-11-08",
     "added_by": "seeded catalog",
     "status": "proposed",
     "say_so": None},
    {"name": "arXiv",
     "url": "https://arxiv.org/",
     "covers": "physics, mathematics, computer science, quantitative biology, statistics, papers, preprints",
     "added_date": "2026-11-08",
     "added_by": "seeded catalog",
     "status": "proposed",
     "say_so": None},
    {"name": "PubMed",
     "url": "https://pubmed.ncbi.nlm.nih.gov/",
     "covers": "medicine, biomedical, biology, health, clinical research, papers",
     "added_date": "2026-11-08",
     "added_by": "seeded catalog",
     "status": "proposed",
     "say_so": None},
]

SOURCE_STATUSES = ("proposed", "approved")


def _seeded_sources():
    return [dict(s) for s in SEEDED_SOURCES]


def load_sources(sources_path=None):
    """All sources in the catalog: the file's rows when the file
    exists, otherwise the seeded catalog (proposed, not trusted).
    A corrupt file is kept aside and the seeds are used, plainly
    — never a crash, never silent loss."""
    data = _load_json(sources_path or SOURCES_FILE, None)
    if data is None:
        return _seeded_sources()
    rows = data.get("sources", [])
    return [r for r in rows if isinstance(r, dict)] \
        if isinstance(rows, list) else _seeded_sources()


def save_sources(rows, sources_path=None):
    _save_json(sources_path or SOURCES_FILE, {"sources": list(rows)})


def list_sources(sources_path=None):
    """Every source in the catalog, proposed and approved alike."""
    return load_sources(sources_path)


def trusted_sources(sources_path=None):
    """Only the approved sources — the only ones research may
    prefer. A source that was never approved is never here."""
    return [r for r in load_sources(sources_path)
            if r.get("status") == "approved"]


def _find_source(rows, name):
    norm = _norm(name)
    return next((r for r in rows if _norm(r.get("name", "")) == norm),
                None)


def _valid_source_url(url):
    from urllib.parse import urlparse

    try:
        parsed = urlparse((url or "").strip())
    except Exception:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def propose_source(name, url, covers, today=None, sources_path=None):
    """Propose an online source. Proposes only — it is recorded
    as status "proposed" with say_so null, and research does NOT
    use it. Returns {"ok", "name", "message"} — or {"ok": False,
    "message"} when the name is already in the catalog or the
    URL is not an http(s) address."""
    day = _today(today)
    name = str(name or "").strip()
    url = str(url or "").strip()
    covers = str(covers or "").strip()
    if not name:
        return {"ok": False, "name": None,
                "message": "Give the source a name first."}
    if not _valid_source_url(url):
        return {"ok": False, "name": name,
                "message": ("%r is not an http:// or https:// address, "
                            "so it cannot be a research source." % url)}
    if not covers:
        return {"ok": False, "name": name,
                "message": "Say what the source covers, so research "
                           "knows when it fits a query."}
    rows = load_sources(sources_path)
    existing = _find_source(rows, name)
    if existing is not None:
        return {"ok": False, "name": existing.get("name"),
                "message": ("%s is already in the catalog as %r — "
                            "proposing it again changes nothing."
                            % (existing.get("name"),
                               existing.get("status")))}
    rows.append({"name": name, "url": url, "covers": covers,
                 "added_date": day, "added_by": "helper",
                 "status": "proposed", "say_so": None})
    save_sources(rows, sources_path)
    return {"ok": True, "name": name,
            "message": ("I found %s (%s) — it covers %s. It is only "
                        "proposed, not trusted: say yes to this exact "
                        "source and I will use it for research. Until "
                        "then I will not prefer it."
                        % (name, url, covers))}


def approve_source(name, say_so=None, today=None, sources_path=None):
    """Approve a proposed source — ONLY with the owner's explicit
    say-so for THAT exact source.

    say_so must be a dict {"by": "owner", "date": "YYYY-MM-DD",
    "source": "<exact source name>"}. Without say-so, or with
    say-so for a different source, nothing is approved and the
    source stays proposed. The say-so is recorded in the row.
    Returns {"ok", "name", "message"}."""
    day = _today(today)
    name = str(name or "").strip()
    rows = load_sources(sources_path)
    row = _find_source(rows, name)
    if row is None:
        return {"ok": False, "name": name,
                "message": "%s is not in the source catalog — propose "
                           "it first." % name}
    if row.get("status") == "approved":
        return {"ok": True, "name": row.get("name"),
                "message": "%s is already a trusted source."
                           % row.get("name")}
    if not isinstance(say_so, dict) or say_so.get("by") != "owner":
        return {"ok": False, "name": row.get("name"),
                "message": ("Say-so must come from the owner, naming "
                            "the exact source — %s is still only "
                            "proposed." % row.get("name"))}
    if _norm(say_so.get("source", "")) != _norm(row.get("name", "")):
        return {"ok": False, "name": row.get("name"),
                "message": ("Your say-so names %r, but the source here "
                            "is %r. Say-so has to name that exact "
                            "source — nothing was approved."
                            % (say_so.get("source"), row.get("name")))}
    row["say_so"] = {"by": "owner",
                     "date": str(say_so.get("date") or day),
                     "source": row.get("name")}
    row["status"] = "approved"
    save_sources(rows, sources_path)
    return {"ok": True, "name": row.get("name"),
            "message": ("%s is now a trusted source for research — "
                        "it will be preferred when it covers a "
                        "query." % row.get("name"))}


def reject_source(name, sources_path=None):
    """Remove a source from the catalog outright (proposed or
    approved alike). Returns {"ok", "name", "message"}."""
    name = str(name or "").strip()
    rows = load_sources(sources_path)
    row = _find_source(rows, name)
    if row is None:
        return {"ok": False, "name": name,
                "message": "%s is not in the source catalog." % name}
    rows = [r for r in rows if r is not row]
    save_sources(rows, sources_path)
    return {"ok": True, "name": row.get("name"),
            "message": ("%s was removed from the source catalog — "
                        "research will not use it." % row.get("name"))}


def _covers_tokens(covers):
    words = set()
    for word in str(covers or "").lower().replace(",", " ").split():
        word = "".join(c for c in word if c.isalnum())
        if len(word) >= 3:
            words.add(word)
    return words


def source_covers_query(source, query):
    """True when a source's `covers` words overlap the query's
    words (words of 3+ letters). A trusted source covering a
    query is what research prefers."""
    query_words = set(_covers_tokens(query))
    return bool(_covers_tokens(source.get("covers", "")) & query_words)


def preferred_sources(query, sources_path=None):
    """Approved sources whose `covers` words match the query,
    in catalog order. Only approved sources can ever be here —
    a proposed source is never preferred."""
    return [s for s in trusted_sources(sources_path)
            if source_covers_query(s, query)]


def offer_to_learn(reply, surface="cli"):
    """The learn offer (Bunny, 2026-11-09 ~21:37 CST: when it
    doesn't know something it looks it up online to learn it,
    OR asks the owner to teach it) — since V37 the offer is
    the BRAIN's own words, not an appended sentence (no canned
    replies): the talk prompt teaches it, in the capabilities
    summary (tools/capabilities.py WHEN_TO_USE), to say plainly
    when it does not know something and offer, in its own
    words, to look it up online or to be taught by the owner.
    So this returns the reply unchanged — there is nothing to
    append any more, on either surface. The ``surface``
    argument stays so the two talk-path call sites do not
    change. Kept as a function (not deleted) so the call
    sites and the tests keep one place for the learn-offer
    behaviour.
    """
    return reply


def _domain_of(url):
    """The domain of a URL, lowercased, without a leading www."""
    host = (url or "").strip().lower()
    host = host.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def _trusted_domain(result_source, trusted):
    """The trusted source a search result came from, or None.

    A result's source is its domain (see tools/research.py). It
    counts as trusted when it matches a trusted source's URL
    domain exactly, or is a subdomain of it (en.wikipedia.org
    under wikipedia.org)."""
    domain = (result_source or "").strip().lower()
    if domain.startswith("www."):
        domain = domain[4:]
    for src in trusted:
        tdom = _domain_of(src.get("url", ""))
        if tdom and (domain == tdom or domain.endswith("." + tdom)):
            return src
    return None


def learn_from_research(query, today=None, sources_path=None,
                        memories_path=None, search_fn=None):
    """Learn one fact by looking it up online — ONLY from a source
    the owner has approved (Bunny, 2026-11-09 ~21:30 CST: learn
    from research, never from untrusted people; ~21:37: when it
    doesn't know something it looks it up to learn it).

    Searches the web, takes the first result from a TRUSTED
    source, and stores it as a learned memory row with the source
    URL and date — so the companion remembers what it learned AND
    where it came from, the way a person remembers where they
    read something. A result from an unapproved source is never
    learned, however good it looks.

    Returns {"ok", "status", "text", "source", "message"}:
    learned / untrusted / not_found / failed. A failed search
    never returns invented findings.
    """
    from tools import research as researchmod  # lazy: research imports learn
    day = _today(today)
    query = (query or "").strip()
    if not query:
        return {"ok": False, "status": "failed", "text": None,
                "source": None,
                "message": "Tell me what to look up first."}
    search = search_fn or researchmod.search
    r = search(query)
    if not r.get("ok"):
        return {"ok": False, "status": "failed", "text": None,
                "source": None,
                "message": r.get("error") or "The search failed."}
    results = r.get("results") or []
    if not results:
        return {"ok": False, "status": "not_found", "text": None,
                "source": None,
                "message": ("I looked up %r but found nothing to "
                            "learn from." % query)}
    trusted = trusted_sources(sources_path)
    if not trusted:
        return {"ok": False, "status": "untrusted", "text": None,
                "source": None,
                "message": ("I found results for %r, but no source "
                            "has been approved yet — approve one with: "
                            "sources approve <name>. I never learn "
                            "from an unapproved source." % query)}
    for hit in results:
        src = _trusted_domain(hit.get("source", ""), trusted)
        if src is None:
            continue
        title = (hit.get("title") or "").strip()
        snippet = (hit.get("snippet") or "").strip()
        url = (hit.get("url") or "").strip()
        text = (title + ": " + snippet).strip(": ") if title else snippet
        if not text:
            continue
        append_memory_row(
            kind="semantic",
            text=text,
            importance=70,
            confidence=70,
            source="research:%s" % _domain_of(url),
            topic=query,
            today=day,
            memories_path=memories_path,
        )
        return {"ok": True, "status": "learned", "text": text,
                "source": url,
                "message": ("Learned: %s\n(from %s, %s)"
                            % (text, url, day))}
    names = ", ".join(s.get("name") for s in trusted)
    return {"ok": False, "status": "untrusted", "text": None,
            "source": None,
            "message": ("I found results for %r, but none from a "
                        "source you've approved (%s). Approve the "
                        "one to learn from with: sources approve "
                        "<name>." % (query, names))}
