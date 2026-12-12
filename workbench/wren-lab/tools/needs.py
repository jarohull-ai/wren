"""Needs assessment — look at a job and say what it needs.

Given a plain-language job ("build a small wooden shelf", "wire a
blinking LED circuit", "fix a leaking tap"), work out everything
needed to build / make / do / figure it out and say it plainly:

- requirements (what counts as done, what must be true first)
- parts / materials
- tools
- steps (in order)
- knowledge (what to know or learn first)

Plus the related capabilities that belong with it: requirements
analysis (constraints, unknowns, what would change the plan),
step planning with order and dependencies, sourcing hints
(generic — where to look, never a live price or a specific
seller), and time / cost estimates LABELED as estimates.

Deterministic template fallback, stdlib only. When a brain IS
available and the caller asks for it (``use_brain=True``), the
brain may add extra notes — those are labeled as model output and
the template sections stand on their own. When no brain is loaded
the result says so plainly: "No brain loaded — this assessment is
from the built-in template, not a model." It never pretends a
model answered when one did not.

No live prices anywhere: costs are rough ranges labeled ESTIMATE,
and the result says to check a supplier for current prices.

Genderless language throughout.
"""

import re
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROJECTS_DIR = BASE / "projects"

SECTIONS = ("requirements", "parts_materials", "tools", "steps",
            "knowledge")

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
}


def slugify(text, max_len=48):
    slug = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return (slug or "job")[:max_len].strip("_") or "job"


def _today():
    return date.today().isoformat()


# ---------------------------------------------------------------------------
# Domain knowledge — generic, offline, no prices
# ---------------------------------------------------------------------------

# Each domain: keywords that select it, and the extra items it adds
# to each section. The generic base (below) always applies too, so
# an unknown job still gets a full five-section answer.
DOMAINS = {
    "electronics": {
        "keywords": ["circuit", "led", "resistor", "capacitor", "pcb",
                     "wire", "wiring", "solder", "arduino", "esp32",
                     "microcontroller", "sensor", "battery", "volt",
                     "electronics", "blinking", "blink"],
        "requirements": [
            "A clear circuit diagram showing every part and every "
            "connection, before anything is soldered.",
            "The supply voltage and the current each part draws — "
            "parts must be rated above both.",
            "A way to test the circuit without power first "
            "(continuity check), then with power.",
        ],
        "parts_materials": [
            "The parts on the circuit diagram, with spares of the "
            "cheap ones (resistors, LEDs).",
            "A breadboard for testing before soldering.",
            "Hook-up wire, and a battery or power supply to match "
            "the circuit voltage.",
        ],
        "tools": [
            "Soldering iron and solder, if the build is permanent.",
            "Wire strippers and cutters.",
            "Multimeter — for checking voltage, continuity, and "
            "shorts.",
        ],
        "steps": [
            "Build the circuit on a breadboard first and test it.",
            "Check for shorts with the multimeter before applying power.",
            "Move to soldered board only once the breadboard version works.",
        ],
        "knowledge": [
            "Ohm's law (voltage, current, resistance) and how to "
            "size a resistor for an LED.",
            "How to read a schematic and a part datasheet.",
            "Soldering safety: hot iron, fumes, lead-free solder handling.",
        ],
        "sourcing": [
            "General electronics suppliers and local electronics shops "
            "carry breadboards, resistors, and LEDs; compare a few for "
            "current prices — none are checked here.",
            "Buy spares of cheap parts: they cost little and save a "
            "stalled build.",
        ],
        "time_estimate": "1–3 hours for a small circuit (ESTIMATE)",
        "cost_estimate": "Parts only, typically a small amount for a "
                         "simple circuit (ESTIMATE — check a supplier "
                         "for current prices)",
        "safety": [
            "Disconnect power before changing wiring.",
            "Never work on mains-powered circuits without training — "
            "low-voltage battery projects only, unless qualified.",
        ],
    },
    "woodworking": {
        "keywords": ["wood", "wooden", "shelf", "table", "chair", "box",
                     "plank", "saw", "carpentry", "furniture", "timber",
                     "plywood", "mdf"],
        "requirements": [
            "Final dimensions (width x depth x height) and where the "
            "piece will live — measure the space twice.",
            "The load it must hold, so the timber thickness and "
            "joints are strong enough.",
            "A finish plan (oil, paint, varnish) — decided before "
            "cutting, since it changes the wood choice.",
        ],
        "parts_materials": [
            "Timber or board cut to size, plus ~10% extra for mistakes.",
            "Wood screws or dowels to suit the joints.",
            "Wood glue, sandpaper (coarse to fine), and the chosen finish.",
        ],
        "tools": [
            "Saw (hand saw or circular saw) and a straight edge or guide.",
            "Drill and drill bits, plus a countersink bit for screws.",
            "Clamps — at least two, to hold pieces while glue dries.",
            "Square and tape measure for marking out.",
        ],
        "steps": [
            "Measure the space and mark out every cut on the timber.",
            "Cut, then dry-fit all pieces before gluing anything.",
            "Glue and screw (or dowel) one joint at a time, checking square.",
            "Sand from coarse to fine, then apply the finish.",
        ],
        "knowledge": [
            "How to measure and mark accurately, and how wood grain "
            "runs (cut with it where it matters).",
            "Basic joints: butt, dowel, and screw joints, and when "
            "each is strong enough.",
            "Sanding order and finish application.",
        ],
        "sourcing": [
            "Timber yards and hardware stores cut board to size — "
            "ask for the cut list, and compare prices (none checked here).",
            "Reclaimed timber works for shelves and boxes if it is "
            "straight and dry.",
        ],
        "time_estimate": "Half a day to a day for a small piece (ESTIMATE)",
        "cost_estimate": "Timber plus screws, glue and finish "
                         "(ESTIMATE — check a timber yard for current prices)",
        "safety": [
            "Eye protection and a dust mask when sawing and sanding.",
            "Keep hands clear of the saw line; clamp the work, never "
            "hold it by hand near the cut.",
        ],
    },
    "metalwork": {
        "keywords": ["metal", "steel", "aluminium", "aluminum", "bracket",
                     "weld", "sheet metal", "brass", "copper pipe"],
        "requirements": [
            "Final dimensions and the load or force the part must take.",
            "The metal type and thickness — it decides the tools and "
            "the joining method.",
            "Corrosion plan (paint, oil, or stainless) if the part "
            "lives outdoors or wet.",
        ],
        "parts_materials": [
            "Metal stock (sheet, bar, or tube) in the chosen type and "
            "thickness, plus ~10% extra.",
            "Fasteners to suit (bolts, rivets, or welding rod).",
            "Cutting fluid or lubricant for drilling metal.",
        ],
        "tools": [
            "Hacksaw or angle grinder with a metal cutting disc.",
            "Drill with metal drill bits (HSS) and a centre punch.",
            "Files and deburring tool — cut metal edges are sharp.",
            "Clamps or a vice to hold the work.",
        ],
        "steps": [
            "Mark out with a scribe or marker and centre-punch hole positions.",
            "Cut oversize, then file to the line.",
            "Drill holes before bending or joining, where possible.",
            "Deburr every edge, then join and finish.",
        ],
        "knowledge": [
            "How to mark and measure metal accurately.",
            "Drill speeds for metal (slow, with lubricant) and why "
            "bits overheat.",
            "Safe grinding and cutting: sparks, heat, and sharp edges.",
        ],
        "sourcing": [
            "Metal stockists and hardware stores sell cut lengths — "
            "compare prices (none checked here).",
            "Offcuts are fine for small brackets if the type and "
            "thickness match.",
        ],
        "time_estimate": "2–5 hours for a small part (ESTIMATE)",
        "cost_estimate": "Metal stock plus fasteners (ESTIMATE — check "
                         "a stockist for current prices)",
        "safety": [
            "Eye protection, gloves, and hearing protection for "
            "grinding; metal edges cut, so deburr before handling.",
            "Hot metal looks the same as cold metal — let cuts cool.",
        ],
    },
    "3d-printing": {
        "keywords": ["3d print", "3d-print", "3d printed", "print a",
                     "filament", "pla", "printer"],
        "requirements": [
            "A 3D model file (STL or 3MF) of the part, checked for "
            "manifold errors before printing.",
            "The part's real dimensions and tolerances — printed "
            "plastic shrinks and holes print small.",
            "Filament type suited to the use (PLA for indoor display, "
            "PETG or better for heat or load).",
        ],
        "parts_materials": [
            "Filament in the chosen material and colour.",
            "A build plate surface that the filament sticks to.",
        ],
        "tools": [
            "A 3D printer with a working build plate and nozzle.",
            "Slicer software (free options exist) to turn the model "
            "into printer instructions.",
            "Calipers for measuring the printed part.",
        ],
        "steps": [
            "Slice the model, check layer height and supports.",
            "Print a small test or calibration piece first.",
            "Print the part, let it cool, remove supports, test the fit.",
        ],
        "knowledge": [
            "How slicing settings (layer height, infill, supports) "
            "change strength and print time.",
            "How to measure a printed part and adjust the model.",
            "Printer safety: hot nozzle and bed, moving parts.",
        ],
        "sourcing": [
            "Filament from a general 3D-printing supplier — compare "
            "prices (none checked here).",
            "Free model sites exist for common parts; a custom part "
            "needs its own model.",
        ],
        "time_estimate": "30 minutes of setup plus print time, which "
                         "depends on size (ESTIMATE)",
        "cost_estimate": "Filament by weight plus printer wear "
                         "(ESTIMATE — check a filament supplier for "
                         "current prices)",
        "safety": [
            "Never touch the nozzle or bed while hot.",
            "Print in a ventilated space; some filaments give off fumes.",
        ],
    },
    "sewing": {
        "keywords": ["sew", "sewing", "fabric", "cloth", "garment",
                     "clothes", "stitch", "hem", "quilt", "curtain"],
        "requirements": [
            "Measurements of the person or object the piece is for.",
            "A pattern (bought, traced, or drafted) in the right size.",
            "Fabric choice matched to the use — stretch, weight, and "
            "wash care matter.",
        ],
        "parts_materials": [
            "Fabric, plus ~10% extra for mistakes and pattern matching.",
            "Matching thread, and a zip, buttons, or elastic if the "
            "pattern calls for them.",
            "Interfacing if the pattern calls for it.",
        ],
        "tools": [
            "Sewing machine (or needle for hand sewing), with the "
            "right needle for the fabric.",
            "Fabric scissors, pins, and a tape measure.",
            "Iron — pressing seams as you go is half the finish.",
        ],
        "steps": [
            "Wash and press the fabric first (it can shrink).",
            "Cut the pattern pieces, following the grain line.",
            "Sew a test seam on a scrap to check tension.",
            "Sew, press each seam, fit, then finish edges and hems.",
        ],
        "knowledge": [
            "How to read a pattern and cut on the grain.",
            "Seam allowances and how to finish a raw edge.",
            "Machine basics: threading, bobbin, tension, and stitch "
            "length.",
        ],
        "sourcing": [
            "Fabric shops (local or online) — compare prices "
            "(none checked here).",
            "Remnants and second-hand fabric work for practice pieces.",
        ],
        "time_estimate": "A few hours for a simple piece (ESTIMATE)",
        "cost_estimate": "Fabric plus notions (ESTIMATE — check a "
                         "fabric shop for current prices)",
        "safety": [
            "Keep fingers clear of the machine needle; unplug the "
            "machine when changing needles.",
            "Iron safety: hot soleplate, steam burns.",
        ],
    },
    "software": {
        "keywords": ["app", "program", "software", "code", "coding",
                     "website", "script", "python", "game", "build an app"],
        "requirements": [
            "A one-paragraph description of what the software must do "
            "and who it is for.",
            "The platform it runs on (phone, PC, web) — it decides "
            "the tools.",
            "What 'done' looks like: one thing it must do, tested, "
            "before adding more.",
        ],
        "parts_materials": [
            "No physical parts — the 'materials' are the code, the "
            "test data, and the docs.",
            "A place to keep the code (version control) from day one.",
        ],
        "tools": [
            "A text editor or IDE, and the language runtime "
            "(for example Python).",
            "Version control to save working states.",
            "A way to run and test it on the target platform.",
        ],
        "steps": [
            "Write down the smallest version that does one useful thing.",
            "Build that, test it, and save the working state.",
            "Add one feature at a time, testing after each.",
        ],
        "knowledge": [
            "The basics of the chosen language and its standard library.",
            "How to test: run it, break it, and check the edges.",
            "How to read an error message and search for its cause.",
        ],
        "sourcing": [
            "Free and open tools only — no paid software is needed "
            "for a first version.",
            "Docs and tutorials for the chosen language are the "
            "supply line; use the official ones first.",
        ],
        "time_estimate": "Hours for a tiny tool, days and up for "
                         "anything bigger (ESTIMATE)",
        "cost_estimate": "No parts cost for a first version with free "
                         "tools (ESTIMATE)",
        "safety": [
            "Keep backups of the code; a lost working version costs "
            "more than any tool.",
            "Do not paste secrets or passwords into code or chats.",
        ],
    },
    "repair": {
        "keywords": ["fix", "repair", "broken", "leaking", "not working",
                     "replace a", "mend"],
        "requirements": [
            "The exact symptom, and when it happens — 'sometimes' "
            "needs a different plan than 'always'.",
            "The make and model, so the right part and manual can be found.",
            "A decision point: repair cost vs replacement cost, "
            "decided before ordering parts.",
        ],
        "parts_materials": [
            "The replacement part, matched by make and model — "
            "measure the old one before ordering.",
            "Consumables for the job (seals, screws, lubricant) as "
            "the manual lists them.",
        ],
        "tools": [
            "The screwdrivers or spanners the item actually uses — "
            "check before starting.",
            "A container for screws and small parts, labelled as they "
            "come out.",
            "A phone camera: photograph each step before taking it apart.",
        ],
        "steps": [
            "Photograph the item assembled, then take it apart in order.",
            "Find the failed part and check why it failed — a new "
            "part in a bad cause fails again.",
            "Fit the replacement, reassemble in reverse order, and test.",
        ],
        "knowledge": [
            "How to find the manual or a teardown guide for the "
            "exact model.",
            "How to test safely after a repair (leaks, shorts, heat).",
            "When to stop: mains, gas, and pressure systems need a "
            "qualified person.",
        ],
        "sourcing": [
            "Spare parts from the maker or a general spares supplier — "
            "match by model number, compare prices (none checked here).",
            "Second-hand parts are fine for non-safety parts if the "
            "model matches exactly.",
        ],
        "time_estimate": "1–3 hours for a simple repair (ESTIMATE)",
        "cost_estimate": "The replacement part plus consumables "
                         "(ESTIMATE — check a spares supplier for "
                         "current prices)",
        "safety": [
            "Disconnect power, water, or gas before opening anything.",
            "Mains, gas, and pressure repairs need a qualified person — "
            "saying so is not a failure, it is the plan.",
        ],
    },
    "robot": {
        "keywords": ["robot", "robotics", "rover", "arm", "servo",
                     "actuator"],
        "requirements": [
            "What the robot must DO, in one sentence, and where it "
            "will do it (floor, table, outdoors).",
            "Power budget: motors and controllers draw real current — "
            "size the battery for it.",
            "A stop plan: how it stops if something goes wrong.",
        ],
        "parts_materials": [
            "Frame material and fasteners for the size of the build.",
            "Motors or servos rated for the load, plus a controller "
            "board and a battery.",
            "Wiring, connectors, and a switch to kill power.",
        ],
        "tools": [
            "Small hand tools (screwdrivers, cutters, strippers).",
            "Multimeter for checking power and wiring.",
            "A computer to program the controller.",
        ],
        "steps": [
            "Build the frame and fit the motors before any wiring.",
            "Wire power first, test motors one at a time.",
            "Add the controller and sensors last, testing each addition.",
        ],
        "knowledge": [
            "Basic electronics: voltage, current, and motor ratings.",
            "How to program the chosen controller board.",
            "Mechanical basics: torque, gearing, and keeping the "
            "centre of mass low.",
        ],
        "sourcing": [
            "Robotics and electronics suppliers carry motors, servos, "
            "and controller boards — compare prices (none checked here).",
            "Standard parts (servos, wheels) are cheaper than custom ones.",
        ],
        "time_estimate": "A weekend for a small robot (ESTIMATE)",
        "cost_estimate": "Motors, controller, battery, and frame "
                         "materials (ESTIMATE — check a supplier for "
                         "current prices)",
        "safety": [
            "Power switch within reach; disconnect the battery when "
            "working on it.",
            "Keep fingers clear of moving parts during testing.",
        ],
    },
}

# What every job gets, whatever the domain.
BASE_SECTIONS = {
    "requirements": [
        "A plain description of the finished job — what 'done' looks like.",
        "Measurements or quantities, taken before buying anything.",
        "The limits: budget, time, space, and what must not be damaged.",
    ],
    "parts_materials": [
        "A list of every part and material, with quantities, before "
        "ordering — plus a few spares of the cheap items.",
    ],
    "tools": [
        "The tools the job needs, checked as present before starting — "
        "a missing tool mid-job costs more time than checking first.",
    ],
    "steps": [
        "Plan the order before starting: measure, then cut or build, "
        "then fit, then test.",
        "Test or check the result before calling the job done.",
    ],
    "knowledge": [
        "What to know before starting — find the guide or manual for "
        "this exact job and read it first.",
        "What to do if it goes wrong, and when to stop and ask "
        "someone qualified.",
    ],
}


def detect_domains(job):
    """Which knowledge domains a job touches (may be more than one)."""
    low = str(job).lower()
    hits = []
    for name, domain in DOMAINS.items():
        if any(kw in low for kw in domain["keywords"]):
            hits.append(name)
    return hits or ["general"]


def _merge(base, extra):
    """Base items first, then domain items not already listed."""
    out = list(base)
    for item in extra:
        if item not in out:
            out.append(item)
    return out


def assess(job, use_brain=False):
    """Assess a job. Returns a dict with the five sections plus
    constraints, unknowns, sourcing, estimates, safety, and a plain
    statement of whether a brain was involved.

    ``use_brain=True`` asks a loaded brain for extra notes; with no
    brain loaded (or a failed call) the template stands alone and
    the result says so. The template sections never depend on a model.
    """
    job_text = str(job or "").strip()
    domains = detect_domains(job_text)
    sections = {}
    for section in SECTIONS:
        items = list(BASE_SECTIONS[section])
        for name in domains:
            domain = DOMAINS.get(name)
            if domain:
                items = _merge(items, domain.get(section, []))
        sections[section] = items
    sourcing = []
    safety = []
    time_est = "Depends on the size of the job (ESTIMATE)"
    cost_est = ("No live prices were checked — cost the parts list "
                "from a supplier (ESTIMATE)")
    for name in domains:
        domain = DOMAINS.get(name)
        if not domain:
            continue
        sourcing = _merge(sourcing, domain.get("sourcing", []))
        safety = _merge(safety, domain.get("safety", []))
        if name != "general":
            time_est = domain.get("time_estimate", time_est)
            cost_est = domain.get("cost_estimate", cost_est)
    if not sourcing:
        sourcing = ["General hardware and craft suppliers carry the "
                    "items on the parts list — compare prices, none "
                    "checked here."]
    # Requirements analysis: constraints, unknowns, what changes the plan.
    unknowns = []
    if not job_text:
        unknowns.append("The job was not described — nothing can be assessed.")
    if len(job_text.split()) < 4:
        unknowns.append("The description is very short — sizes, "
                        "quantities, and the finished result are not "
                        "stated, so the plan below is generic.")
    if not re.search(r"\d", job_text):
        unknowns.append("No sizes, counts, or measurements were given — "
                        "measure before buying anything.")
    constraints = [
        "Budget: cost the parts list before ordering; the estimates "
        "below are rough, not quotes.",
        "Time: the time estimate assumes the tools are on hand and "
        "the first attempt works.",
        "Skill: if any step needs a qualified person (mains, gas, "
        "pressure, structural), that step belongs to them.",
    ]
    plan_notes = [
        "Do the steps in order — each one depends on the one before it.",
        "If a step fails its check, stop and fix it there; later "
        "steps built on a bad step have to be redone.",
    ]
    brain_notes = []
    brain_used = False
    if use_brain:
        brain_notes, brain_used = _brain_extra_notes(job_text)
    return {
        "job": job_text,
        "domains": domains,
        "sections": sections,
        "constraints": constraints,
        "unknowns": unknowns,
        "plan_notes": plan_notes,
        "sourcing": sourcing,
        "safety": safety,
        "estimates": {
            "time": time_est,
            "cost": cost_est,
            "note": "Both are rough ESTIMATES from the template, not "
                    "quotes. No live prices were checked.",
        },
        "brain_notes": brain_notes,
        "brain_used": brain_used,
        "source": ("model + template" if brain_used
                   else "template only — no brain loaded, so this "
                        "assessment is from the built-in template, "
                        "not a model"),
    }


def _brain_extra_notes(job_text):
    """Ask a loaded brain for three things a checklist might miss.

    Returns (notes, used). Any failure or no brain -> ([], False).
    The notes are labeled as model output by the renderer.
    """
    try:
        from tools import brain
        route = brain.route("plan")
        if not route.get("model"):
            return [], False
        out = brain.generate(
            "plan",
            "List three things a checklist might miss for this job, "
            "one per line, plain words, no prices: %s" % job_text,
            max_tokens=150)
        if not out.get("ok"):
            return [], False
        notes = [line.strip(" -•\t") for line in
                 (out.get("text") or "").splitlines()
                 if line.strip()]
        return notes[:5], bool(notes)
    except Exception:
        return [], False


def render_text(result):
    """Render an assessment as plain text with all five sections."""
    lines = ["Needs assessment — %s" % (result["job"] or "(no job given)"),
             "Date: %s" % _today(),
             "Source: %s" % result["source"],
             "Domains: %s" % ", ".join(result["domains"]),
             ""]
    headings = {
        "requirements": "1. Requirements — what counts as done",
        "parts_materials": "2. Parts and materials",
        "tools": "3. Tools",
        "steps": "4. Steps, in order",
        "knowledge": "5. Knowledge — what to know or learn first",
    }
    for key in SECTIONS:
        lines.append(headings[key])
        for item in result["sections"][key]:
            lines.append("  - " + item)
        lines.append("")
    lines.append("Constraints and what would change the plan")
    for item in result["constraints"]:
        lines.append("  - " + item)
    lines.append("")
    lines.append("Unknowns — things the description did not say")
    for item in result["unknowns"] or ["None — the description covered "
                                       "the basics."]:
        lines.append("  - " + item)
    lines.append("")
    lines.append("Step planning notes")
    for item in result["plan_notes"]:
        lines.append("  - " + item)
    lines.append("")
    lines.append("Sourcing hints (generic — no live prices, no specific seller)")
    for item in result["sourcing"]:
        lines.append("  - " + item)
    lines.append("")
    lines.append("Time and cost (ESTIMATES, not quotes)")
    lines.append("  - Time: %s" % result["estimates"]["time"])
    lines.append("  - Cost: %s" % result["estimates"]["cost"])
    lines.append("  - %s" % result["estimates"]["note"])
    lines.append("")
    lines.append("Safety")
    for item in result["safety"] or ["No specific safety notes for "
                                     "this job — stop and check before "
                                     "any step that feels unsafe."]:
        lines.append("  - " + item)
    if result.get("brain_notes"):
        lines.append("")
        lines.append("Extra notes from the model (brain output, not the template)")
        for item in result["brain_notes"]:
            lines.append("  - " + item)
    return "\n".join(lines) + "\n"


def generate_needs(job, out_dir=None, name=None, use_brain=False):
    """Assess a job and save the report as a real file.

    Writes ``needs_<slug>.txt`` under ``projects/<slug>/`` (or
    ``out_dir``). Returns a result dict with ``ok``, ``files`` and
    the assessment itself.
    """
    result = assess(job, use_brain=use_brain)
    slug = name or slugify(job)
    text = render_text(result)
    out = Path(out_dir) if out_dir else PROJECTS_DIR / slug
    out.mkdir(parents=True, exist_ok=True)
    path = out / ("needs_%s.txt" % slug)
    path.write_text(text, encoding="utf-8")
    result = dict(result)
    result.update({"ok": True, "files": [str(path)], "slug": slug})
    return result
