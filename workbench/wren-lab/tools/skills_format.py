"""The skill format (Stage 4 S7) — SKILL.md folders, PC side.

The design's order: instruction + built-in-tool skills
first, scripts second, the Kotlin MCP client last — and
only after the PC client has run clean for a while.

What exists already: the watch half (watch-and-learn
procedures) and the skill-learning installer
(`tools/skill_learning.py`: find a free tool, install
only after the owner's explicit yes for that exact tool)
plus the learned-skills record (`tools/learn.py`'s
`skills.json`). What did not exist, on either platform,
is the skill format itself: a SKILL.md folder loader with
a manifest gate. This module is the format, built on the
PC where it can be proven; the phone reads it at port
time.

A skill is a folder: `<skills-dir>/<slug>/SKILL.md` plus
an optional `manifest.json`. The SKILL.md carries a
frontmatter block (`---` ... `---`: name, description,
version, kind, calls) and the instructions body. Three
kinds:

- `instruction` — instructions plus a call to a
  capability Wren already has. Works on day one, no new
  code: the skill file is data, the capability it calls
  already exists.
- `script` — a Python script to run. On the PC it runs
  locally, explicitly, never at load. From the phone it
  is a PC call over the tailnet (see call_pc_skill) — the
  phone never runs a script itself, ever.
- `mcp` — blocked. The PC MCP client does not exist yet
  (decision 47 is open: which single local server first,
  and whether Wren exposing its own tools via MCP is
  wanted at all), so the Kotlin client waits on it having
  run clean. An mcp skill loads as blocked and never runs.

The manifest gate: a skill loads only when its manifest
(or its frontmatter) declares its kind, its version, and
what it calls. No manifest, a bad version, or an unknown
kind is a plain refusal — never loaded on a guess. A
skill may not write or install another skill: the gate
refuses any skill whose calls include skill-writing or
skill-installing capabilities, and a script may not
import the skills modules. The loader never executes
anything — loading is data-only; running is a separate,
explicit call.

The tailnet call path rides the `sync` switch (default
OFF, Stage 2 S8): a script skill that needs the PC
cannot run when sync is off, and says so plainly. The
call goes to a tailnet address only (100.64.0.0/10) —
anything else is refused. The PC side of the call is
`handle_skill_call`: it loads the skill from the PC's
skills dir, runs it there, and returns the result. The
phone never runs a script itself — the phone path has no
script executor, and a test guards that line.

Stdlib only. Never raises.
"""

import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
DEFAULT_SKILLS_DIR = SELF_DIR / "skills"

KINDS = ("instruction", "script", "mcp")
FORMAT_VERSION = 1

# Calls a skill may never make: writing or installing
# another skill. The gate refuses the skill at load when
# any of these appear in its calls (or in its script's
# imports, checked separately at run time).
FORBIDDEN_CALLS = (
    "write_skill", "install_skill", "create_skill",
    "learn_skill", "skill_learning.install",
    "skills_format.write", "write_file:skills",
    "install_tool",
)

# The tailnet range (same rule as tools/sync.py):
# 100.64.0.0/10, CGNAT. Anything else is not the tailnet.
TAILNET_RE = re.compile(r"^100\.(6[4-9]|[7-9]\d|1[0-1]\d|12[0-7])\.")


def _is_tailnet_ip(ip):
    try:
        if not isinstance(ip, str):
            return False
        if not TAILNET_RE.match(ip.strip()):
            return False
        parts = ip.strip().split(".")
        return len(parts) == 4 and all(
            0 <= int(p) <= 255 for p in parts[2:])
    except Exception:
        return False


def _parse_frontmatter(text):
    """The `---` block at the top of a SKILL.md: plain
    `key: value` lines. Returns (frontmatter dict, body).
    No YAML library — the block is simple on purpose."""
    try:
        lines = (text or "").splitlines()
        if not lines or lines[0].strip() != "---":
            return {}, text or ""
        fm = {}
        i = 1
        while i < len(lines) and lines[i].strip() != "---":
            line = lines[i]
            if ":" in line:
                key, _, value = line.partition(":")
                fm[key.strip().lower()] = value.strip()
            i += 1
        body = "\n".join(lines[i + 1:]) if i < len(lines) else ""
        return fm, body
    except Exception:
        return {}, text or ""


def _load_manifest(folder):
    """The manifest: manifest.json when it exists, else the
    frontmatter's own fields. Returns a dict (possibly
    empty). Never raises."""
    try:
        path = Path(folder) / "manifest.json"
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        return {}
    except (OSError, ValueError):
        return {}


def _check_forbidden(calls):
    """The first forbidden call in the list, or None."""
    for call in calls or []:
        for forbidden in FORBIDDEN_CALLS:
            if forbidden in str(call):
                return str(call)
    return None


def load_skill(slug, skills_dir=None):
    """Load one skill folder. Returns {"ok", "skill"} or
    {"ok": False, "reason"}. Loading is data-only: nothing
    is executed, and a script is read, never run. The
    manifest gate refuses a skill with no manifest, a bad
    version, an unknown kind, or a forbidden call — plainly,
    with the reason named."""
    try:
        slug = (slug or "").strip()
        if not slug or "/" in slug or "\\" in slug \
                or slug.startswith("."):
            return {"ok": False,
                    "reason": "That is not a skill name."}
        folder = Path(skills_dir) if skills_dir else \
            DEFAULT_SKILLS_DIR
        folder = folder / slug
        md_path = folder / "SKILL.md"
        try:
            text = md_path.read_text(encoding="utf-8")
        except OSError:
            return {"ok": False,
                    "reason": ("There is no skill called %r — "
                               "no SKILL.md in its folder." % slug)}
        fm, body = _parse_frontmatter(text)
        manifest = _load_manifest(folder)
        merged = dict(fm)
        merged.update(manifest)
        kind = (merged.get("kind") or "").strip().lower()
        version = str(merged.get("version") or "").strip()
        if not kind and not version and not manifest:
            return {"ok": False,
                    "reason": ("Skill %r has no manifest and no "
                               "frontmatter — it cannot be loaded "
                               "on a guess." % slug)}
        if kind not in KINDS:
            return {"ok": False,
                    "reason": ("Skill %r has an unknown kind %r — "
                               "kinds are instruction, script, "
                               "mcp." % (slug, kind))}
        try:
            version_num = int(version)
        except (TypeError, ValueError):
            version_num = None
        if version_num != FORMAT_VERSION:
            return {"ok": False,
                    "reason": ("Skill %r is format version %r — "
                               "this build reads version %d only."
                               % (slug, version, FORMAT_VERSION))}
        calls = []
        raw_calls = merged.get("calls") or ""
        if isinstance(raw_calls, str):
            calls = [c.strip() for c in raw_calls.split(",")
                     if c.strip()]
        elif isinstance(raw_calls, list):
            calls = [str(c).strip() for c in raw_calls
                     if str(c).strip()]
        forbidden = _check_forbidden(calls)
        if forbidden:
            return {"ok": False,
                    "reason": ("Skill %r may not call %r — a skill "
                               "may never write or install another "
                               "skill." % (slug, forbidden))}
        script_path = folder / "script.py"
        skill = {"slug": slug,
                 "name": merged.get("name") or slug,
                 "description": merged.get("description") or "",
                 "kind": kind, "version": version_num,
                 "calls": calls, "body": body.strip(),
                 "folder": str(folder),
                 "has_script": script_path.is_file(),
                 "blocked": kind == "mcp",
                 "blocked_reason": ("The PC MCP client does not "
                                    "exist yet (decision 47 is "
                                    "open) — the Kotlin client "
                                    "waits on it having run clean."
                                    ) if kind == "mcp" else ""}
        return {"ok": True, "skill": skill}
    except Exception as e:
        return {"ok": False,
                "reason": ("Skill %r could not be loaded (%s)."
                           % (slug, e.__class__.__name__))}


def list_skills(skills_dir=None):
    """Every skill folder, loaded or refused with its
    reason. Returns {"loaded": [...], "refused": [...]}.
    Never raises."""
    try:
        folder = Path(skills_dir) if skills_dir else \
            DEFAULT_SKILLS_DIR
        loaded = []
        refused = []
        if not folder.is_dir():
            return {"loaded": [], "refused": []}
        for entry in sorted(folder.iterdir()):
            if not entry.is_dir():
                continue
            if entry.name.startswith("."):
                continue
            result = load_skill(entry.name, skills_dir)
            if result.get("ok"):
                loaded.append(result["skill"])
            else:
                refused.append({"slug": entry.name,
                                "reason": result.get("reason", "")})
        return {"loaded": loaded, "refused": refused}
    except Exception:
        return {"loaded": [], "refused": []}


def _script_imports_forbidden(script_text):
    """A script may not import the skills modules — a
    script that installs or writes skills is refused at
    run time, not just at load. Returns the first bad
    import, or None."""
    try:
        for line in (script_text or "").splitlines():
            stripped = line.strip()
            if stripped.startswith("import ") or \
                    stripped.startswith("from "):
                if "skill_learning" in stripped or \
                        "skills_format" in stripped or \
                        "learn" in stripped.split():
                    return stripped
        return None
    except Exception:
        return None


def _log_use(skill, skills_dir, ok=True):
    """Log one skill run for tending (Stage 5 S3). Lazy
    import — skills_tending imports this module, so a
    top-level import would be a cycle. Never raises: if the
    log cannot be written, the skill still ran. The log
    lives next to the skills folder, so a temp skills dir
    in a test gets a temp log, never the real one."""
    try:
        from tools import skills_tending as tendmod
        tendmod.log_use((skill or {}).get("slug") or "",
                        job="run", ok=ok, skills_dir=skills_dir)
    except Exception:
        pass


def run_skill(skill, args=None, capabilities=None,
              skills_dir=None):
    """Run a loaded skill. Returns {"ok", "result"} or
    {"ok": False, "reason"}. Instruction skills call a
    capability the caller provides (built-in tools only —
    the registry is the caller's, and the skill file is
    data). Script skills run their script locally, on the
    PC, explicitly — never at load, never on the phone.
    MCP skills are blocked and never run. Never raises."""
    try:
        skill = skill or {}
        kind = skill.get("kind")
        if kind == "mcp":
            return {"ok": False,
                    "reason": skill.get("blocked_reason") or
                    "That skill is blocked."}
        if kind == "instruction":
            calls = skill.get("calls") or []
            if not calls:
                return {"ok": False,
                        "reason": ("Skill %r names no capability "
                                   "to call." % skill.get("slug"))}
            capabilities = capabilities or {}
            name = calls[0]
            fn = capabilities.get(name)
            if fn is None:
                return {"ok": False,
                        "reason": ("Skill %r calls %r, which is "
                                   "not a capability here."
                                   % (skill.get("slug"), name))}
            try:
                result = fn(*(args or []))
                _log_use(skill, skills_dir, ok=True)
                return {"ok": True, "result": result}
            except Exception as e:
                _log_use(skill, skills_dir, ok=False)
                return {"ok": False,
                        "reason": ("That capability failed (%s)."
                                   % e.__class__.__name__)}
        if kind == "script":
            folder = Path(skill.get("folder") or "")
            script_path = folder / "script.py"
            try:
                script_text = script_path.read_text(
                    encoding="utf-8")
            except OSError:
                return {"ok": False,
                        "reason": ("Skill %r has no script.py to "
                                   "run." % skill.get("slug"))}
            bad = _script_imports_forbidden(script_text)
            if bad:
                return {"ok": False,
                        "reason": ("That script imports %r — a "
                                   "script may never write or "
                                   "install another skill."
                                   % bad)}
            try:
                result = subprocess.run(
                    ["python3", str(script_path),
                     *(str(a) for a in (args or []))],
                    capture_output=True, text=True, timeout=60,
                    cwd=str(folder))
            except subprocess.TimeoutExpired:
                _log_use(skill, skills_dir, ok=False)
                return {"ok": False,
                        "reason": ("That script ran longer than a "
                                   "minute and was stopped.")}
            except Exception as e:
                _log_use(skill, skills_dir, ok=False)
                return {"ok": False,
                        "reason": ("That script could not run (%s)."
                                   % e.__class__.__name__)}
            if result.returncode != 0:
                _log_use(skill, skills_dir, ok=False)
                return {"ok": False,
                        "reason": ("That script failed: %s"
                                   % (result.stderr.strip()
                                      or "no reason given"))}
            _log_use(skill, skills_dir, ok=True)
            return {"ok": True,
                    "result": result.stdout.strip()}
        return {"ok": False,
                "reason": ("Skill %r has an unknown kind."
                           % skill.get("slug"))}
    except Exception as e:
        return {"ok": False,
                "reason": ("That skill could not run (%s)."
                           % e.__class__.__name__)}


def mcp_client_status():
    """The Kotlin MCP client, reported blocked — not built.
    The PC MCP client does not exist yet (decision 47 is
    open: which single local server first, and whether Wren
    exposing its own tools via MCP is wanted at all), so
    the Kotlin client waits on the PC client having run
    clean. Building a phone client to a server that does
    not exist would be a hollow feature."""
    return {"blocked": True,
            "reason": ("The PC MCP client does not exist yet "
                       "(decision 47 is open) — the Kotlin MCP "
                       "client waits on it having run clean for "
                       "a while. Nothing is built here; the "
                       "instruction and script halves are the "
                       "ones that work.")}


# ---------------------------------------------------------------------------
# The tailnet call path (phone -> PC)
# ---------------------------------------------------------------------------

def handle_skill_call(slug, args=None, skills_dir=None,
                      capabilities=None):
    """The PC side of a phone's skill call: load the skill
    from the PC's skills dir, run it here, return the
    result. The script runs on the PC, never on the phone.
    Returns {"ok", "result"} or {"ok": False, "reason"}.
    Never raises."""
    try:
        loaded = load_skill(slug, skills_dir)
        if not loaded.get("ok"):
            return {"ok": False, "reason": loaded.get("reason")}
        return run_skill(loaded["skill"], args=args,
                         capabilities=capabilities,
                         skills_dir=skills_dir)
    except Exception as e:
        return {"ok": False,
                "reason": ("That skill call failed (%s)."
                           % e.__class__.__name__)}


def call_pc_skill(pc_address, slug, args=None,
                  transport=None, switches=None, timeout=30):
    """Call a skill on the PC, over the tailnet, from the
    phone. The phone never runs a script itself — this call
    IS the script path, and it always goes to the PC. Rides
    the `sync` switch: when sync is off, the call refuses
    plainly. The address must be a tailnet address
    (100.64.0.0/10); anything else is refused. `transport`
    is a test hook: a callable (address, slug, args) that
    returns the PC's answer — the faked tailnet endpoint.
    Without one, the call goes over HTTP to the PC's skill
    endpoint. Returns {"ok", "result"} or {"ok": False,
    "reason"}. Never raises."""
    try:
        switches = switches or {}
        if not switches.get("sync"):
            return {"ok": False,
                    "reason": ("Sync is OFF — the phone cannot "
                               "reach the PC. Turn sync on first; "
                               "a skill that needs the PC cannot "
                               "run without it.")}
        pc_address = (pc_address or "").strip()
        if not _is_tailnet_ip(pc_address):
            return {"ok": False,
                    "reason": ("That is not a tailnet address — "
                               "skill calls go to the PC over the "
                               "tailnet only (100.64.0.0/10).")}
        if transport is not None:
            try:
                return transport(pc_address, slug, args or [])
            except Exception as e:
                return {"ok": False,
                        "reason": ("That PC call failed (%s)."
                                   % e.__class__.__name__)}
        url = "http://%s:8321/skill/%s" % (pc_address, slug)
        try:
            data = json.dumps(
                {"args": list(args or [])}).encode("utf-8")
            req = urllib.request.Request(
                url, data=data, method="POST",
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(
                    req, timeout=timeout) as r:
                payload = json.loads(r.read().decode("utf-8"))
            if not isinstance(payload, dict):
                return {"ok": False,
                        "reason": ("The PC's answer could not be "
                                   "read.")}
            return payload
        except urllib.error.URLError:
            return {"ok": False,
                    "reason": ("The PC at %s could not be reached "
                               "— the tailnet is not up, or the PC "
                               "is off. The skill says so plainly "
                               "instead of failing silently."
                               % pc_address)}
        except Exception as e:
            return {"ok": False,
                    "reason": ("That PC call failed (%s)."
                               % e.__class__.__name__)}
    except Exception as e:
        return {"ok": False,
                "reason": ("That PC call failed (%s)."
                           % e.__class__.__name__)}
