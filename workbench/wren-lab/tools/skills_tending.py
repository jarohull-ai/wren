"""Tending the skills library (Stage 5 S3, decision 76).

A skill is a SKILL.md folder in self/skills/ (tools/skills_format.py).
Tending means: know which skills get used, and retire the ones
nobody uses — nothing more.

Rules, kept as code, not prose:

  * NO CAP. Bunny, Nov 12 ~02:55: "Can't it just have as many
    skills as needed?" There is no cap on the number of skills
    anywhere in this module — no ~20, no backstop, nothing.
    Wren decides for itself when enough is enough.
  * Usage logging first, pruning second. Pruning without usage
    data is guessing, so nothing is retired until it has been
    logged as unused — and a skill the owner uses never
    disappears: prune retires ONLY zero-use skills.
  * Retire, never delete. A retired skill's folder is MOVED
    to self/skills_retired/<slug>/, where the owner can put it
    back. Nothing is deleted (the no-fade rule: memories and
    work stay; a retired skill is shelved, not erased).
  * Tending never breaks a run. Logging a use is best-effort:
    if the log cannot be written, the skill still runs and
    nobody hears about it.

The usage log is self/skills_usage.jsonl — one JSON line per
skill run: {"slug", "when", "job", "ok"}. ``job`` is how it
was run ("run" from the CLI, "call" from the phone); ``ok``
is whether the run itself worked — a skill that only ever
fails still counts as used, because the owner tried it, and
a failing skill is hers to fix or remove, not the
pruner's to guess at.

Ask-or-lookup (Bunny, Nov 12 ~15:31): usage is a fact about
what happened, not a setting — it is recorded, never set
permanently, and re-read fresh every time tending runs.
"""

import json
import shutil
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
USAGE_FILENAME = "skills_usage.jsonl"
RETIRED_DIRNAME = "skills_retired"


def _usage_path(base=None, skills_dir=None):
    """The usage log. It lives next to the skills folder, in
    self/ — so a temp skills dir in a test gets a temp log,
    never the real one."""
    if skills_dir is not None:
        return Path(skills_dir).parent / USAGE_FILENAME
    if base is not None:
        return Path(base) / "self" / USAGE_FILENAME
    return SELF_DIR / USAGE_FILENAME


def _skills_dir(base=None, skills_dir=None):
    if skills_dir is not None:
        return Path(skills_dir)
    if base is not None:
        return Path(base) / "self" / "skills"
    from tools import skills_format as sfmod
    return sfmod.DEFAULT_SKILLS_DIR


def log_use(slug, job="", ok=True, base=None, skills_dir=None):
    """Log one skill run. Never raises — tending never breaks
    a run. Returns True when the line was written."""
    slug = (slug or "").strip()
    if not slug:
        return False
    try:
        path = _usage_path(base=base, skills_dir=skills_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = {"slug": slug,
                "when": datetime.now().isoformat(timespec="seconds"),
                "job": str(job or ""),
                "ok": bool(ok)}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, sort_keys=True) + "\n")
        return True
    except Exception:
        return False


def usage_counts(base=None, skills_dir=None):
    """What the log says: {"counts": {slug: runs},
    "last_used": {slug: iso-when}}. A missing log is zero
    uses everywhere, never an error."""
    counts = {}
    last_used = {}
    try:
        path = _usage_path(base=base, skills_dir=skills_dir)
        if not path.exists():
            return {"counts": counts, "last_used": last_used}
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            slug = (row.get("slug") or "").strip()
            if not slug:
                continue
            counts[slug] = counts.get(slug, 0) + 1
            when = row.get("when") or ""
            if when and when > last_used.get(slug, ""):
                last_used[slug] = when
    except Exception:
        pass
    return {"counts": counts, "last_used": last_used}


def installed_slugs(base=None, skills_dir=None):
    """The slugs of the skills actually installed (loaded,
    not refused). A refused folder is broken, not unused —
    tending leaves it alone and says so separately."""
    from tools import skills_format as sfmod
    result = sfmod.list_skills(
        skills_dir=_skills_dir(base=base, skills_dir=skills_dir))
    return [s.get("slug") for s in result.get("loaded", [])
            if s.get("slug")]


def unused_slugs(base=None, skills_dir=None):
    """Installed skills with zero logged uses."""
    counts = usage_counts(base=base, skills_dir=skills_dir)["counts"]
    return [slug for slug in installed_slugs(
        base=base, skills_dir=skills_dir)
        if counts.get(slug, 0) == 0]


def retire_unused(base=None, skills_dir=None, dry_run=True):
    """Retire the zero-use skills — move their folders to
    self/skills_retired/, never delete. A dry run retires
    nothing and only says what would go. Returns {"retired",
    "kept", "skipped", "dry_run", "message"}. Never raises."""
    try:
        counts = usage_counts(base=base, skills_dir=skills_dir)
        slugs = installed_slugs(base=base, skills_dir=skills_dir)
        unused = [s for s in slugs
                  if counts["counts"].get(s, 0) == 0]
        kept = [s for s in slugs if s not in unused]
        sdir = _skills_dir(base=base, skills_dir=skills_dir)
        retired_dir = sdir.parent / RETIRED_DIRNAME
        retired = []
        skipped = []
        if not dry_run:
            retired_dir.mkdir(parents=True, exist_ok=True)
            for slug in unused:
                src = sdir / slug
                dst = retired_dir / slug
                if not src.is_dir():
                    skipped.append(slug)
                    continue
                if dst.exists():
                    skipped.append(slug)
                    continue
                try:
                    shutil.move(str(src), str(dst))
                    retired.append(slug)
                except Exception:
                    skipped.append(slug)
        if dry_run:
            message = ("Dry run — nothing was retired. These "
                       "skills have never been used and would be "
                       "retired: %s."
                       % (", ".join(unused) if unused
                          else "(none — every skill has been used)"))
        else:
            message = (
                "Retired %d skill(s) to %s/: %s. %d kept "
                "(used at least once). %s"
                % (len(retired), RETIRED_DIRNAME,
                   ", ".join(retired) if retired else "(none)",
                   len(kept),
                   ("Skipped (already retired, or the folder was "
                    "gone): %s." % ", ".join(skipped))
                   if skipped else "Nothing was skipped."))
        return {"retired": retired if not dry_run else [],
                "would_retire": list(unused),
                "kept": kept, "skipped": skipped,
                "dry_run": bool(dry_run), "message": message}
    except Exception as e:
        return {"retired": [], "would_retire": [], "kept": [],
                "skipped": [], "dry_run": bool(dry_run),
                "message": ("Tending could not run (%s) — nothing "
                            "was retired." % e.__class__.__name__)}


def tending_summary(base=None, skills_dir=None):
    """The library's state in plain words: how many skills,
    which were used and when, which never were."""
    counts = usage_counts(base=base, skills_dir=skills_dir)
    slugs = installed_slugs(base=base, skills_dir=skills_dir)
    lines = ["Skills: %d installed." % len(slugs)]
    if not slugs:
        lines.append("No skills yet — skills live in self/skills/, "
                     "one folder per skill, each with a SKILL.md.")
        return "\n".join(lines)
    for slug in sorted(slugs):
        n = counts["counts"].get(slug, 0)
        last = counts["last_used"].get(slug, "")
        if n:
            lines.append("- %s: used %d time(s)%s"
                         % (slug, n,
                            (", last %s" % last) if last else ""))
        else:
            lines.append("- %s: never used" % slug)
    return "\n".join(lines)
