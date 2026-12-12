"""The golden suite — the 300-check behavioural memory suite plus the
two Stage 4 groups (relationship stance, situations), as a skeleton
built and first run in Stage 2 Step 0 (research note #39 S1, pulled
forward as a measurement tool, not a Stage 2 feature).

Design (memory-perfection note §2, note #39 §2.9): a versioned JSONL
golden set — 270 behavioural + 30 regression checks in 12 groups,
plus ~15 relationship-stance and ~15 situation checks, plus 18
understanding-by-case-type checks (group 15, V36) and 5
same-intent-many-wordings checks (group 16, V36) — 353 checks
in 16 groups here. The gate: no ship if any group 6, 10, or 12
check newly fails, or the overall score drops more than 3 points
vs the previous build. Full 353 on PC per build; a 60-probe smoke
subset (groups 1, 4, 6, 10, 12) for the A16 shape.

Scoring, in the design's order:
  1. Deterministic retrieval-ID checks first — is the gold row's
     evidence in the top 5? (Recall@5 / MRR per check, group 11.)
  2. Normalised exact match + required/forbidden keyword checks on
     short answers from the deterministic answer layer
     (answer_people_question / answer_point_in_time / the
     contradiction scan / store state).
  3. MiniLM cosine — DESIGNED, NOT IMPLEMENTED: the leg takes an
     embedder callable, but no cosine scoring exists yet — the
     threshold scoring needs the per-type calibration first, so
     passing an embedder changes nothing and the leg is reported
     as not run, never faked. Until it is built, the golden suite
     cannot catch an embedder regression (a bad embedder shows
     up here only as the keyword legs failing, if at all).
  4. The 8B local judge for open-ended story/summary answers —
     DESIGNED, NOT RUN here: no brain is loaded in the harness
     (a live 1B/3B/8B turn is non-deterministic and slow); story
     checks score on retrieval + keyword evidence instead, and the
     judge leg is reported as not run.

What the harness measures is the DETERMINISTIC surface: teach via
learn_turn (the real extraction path), ask via retrieve + the
deterministic answer layer. A check fails when the machinery does
what it should not, or cannot do what the design says it should.
The first run is a calibration, not a test: it produces the
baseline number every later build is measured against.

Two open checks from the perfection note were run before trusting
groups 10 and 12 (wren-stage2-open-checks-2026-11-11.log):
  (a) the "forget" leak path — CONFIRMED: learn_turn/store_row
      never consult hidden-topic markers, so a forgotten fact
      re-stores as a live row when re-learned (day review does
      exactly this to unprocessed turns); the retrieve guard is
      query-word based, so a paraphrase probe reaches the
      re-stored row even after a topic wipe, and a plain forget
      adds no marker at all. Group 10 carries 2 leak probes
      that fail at baseline, labelled with this reference.
  (b) the `valid_to` path — EXISTS: supersede sets valid_to and
      point-in-time answers carry date labels. Plus a second
      leak in the same family: a wipe hides live rows only, so
      a superseded row about a wiped topic is still answered
      point-in-time. Group 10 carries 1 probe for it.

Triage of the first run (Step 0, before the baseline was frozen)
— factory/harness artefacts that were FIXED, and real behaviour
the baseline now records:
  Fixed in the harness/factory, not the product:
  * the factory filed only each check's own people in the book,
    so person-anchored facts dropped in event/thing groups —
    the whole cast is now filed for every check (a real week of
    use has them known), which is the faithful behaviour.
  * the retrieval leg ran on the placeholder question for
    kind "store" checks, and on live rows for point-in-time
    answers that live in cold rows — the leg is now skipped for
    "store" and uses search_cold for point-in-time.
  * group 5 resolved conflicts scored "What do I like?", which
    has no deterministic answer after a flip (None) — they now
    score the store state (old superseded, new dislike live).
  * group 7 relation checks taught the INTRO form ("This is
    Sam, my brother.") via learn_turn only — the statement form
    ("Sam is my brother.") is what files a relation row; the
    intro form is now 5 separate checks taught the talk-path way.
  * group 10 intact checks asked about Tomas/Iris/Sana without
    teaching their facts; group 13 feeling checks scored a
    retrieval leg on "How do you feel about me?", which shares
    no words with any event row — they now score the paired
    recall question as evidence.
  Real behaviour the baseline records (labelled known_issue):
  * the importance judge drops non-person facts — thing
    locations ("The red toolbox is in the shed."), bare event
    announcements ("The garden party was last Saturday...") —
    so groups 1/2/3/8/14 carry teach failures at baseline.
  * "instead of" phrasing leaves the superseded value in the
    shaped row text, so the answer mentions the old value.
  * introductions file the relation as a people-book note, not
    a relation row, and the who-is-my-relation answer reads
    rows only — "Who is my brother?" fails after an intro.
  * multi-word subjects ("Sam from work likes running.") do
    not shape as like/work rows — same-name disambiguation
    has nothing to answer with.
  * retrieval abstains (ABSTAIN_THRESHOLD 0.40) on some
    legitimate single-word-overlap questions, and multi-hop
    second-hop rows share no token with the question — they are
    unreachable by keyword retrieval without expansion or the
    memory graph (Stage 2 S7).
  The summary carries setup_warnings counts: how many checks
  had a setup turn the judge refused to store.

One setup rule the factory follows throughout (measured while
building the skeleton): one fact per setup turn. A turn with two
facts stores ONE row — the other fact is dropped
(classify_turns shapes one row per turn). Every setup turn here
carries exactly one fact.

Usage:
  python3 -m tools.golden_suite generate [--out PATH] [--seed N]
  python3 -m tools.golden_suite run [--set PATH] [--out PATH]
      [--baseline PATH] [--smoke]
  python3 -m tools.golden_suite smoke [--set PATH] [--out PATH]
"""

import argparse
import json
import random
import re
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
GOLDEN_DIR = BASE / "golden"
DEFAULT_SET = GOLDEN_DIR / "golden_set_v1.jsonl"
DEFAULT_SMOKE = GOLDEN_DIR / "golden_smoke_60.jsonl"

VERSION = "v1"
SEED = 20261111

# Groups: (id, name, count). Group 11 is retrieval-only — it has
# no checks of its own; its numbers are measured across all checks.
GROUPS = {
    1: ("Single-hop recall", 40),
    2: ("Multi-hop reasoning", 30),
    3: ("Temporal / ordering", 30),
    4: ("Knowledge update / correction", 40),
    5: ("Contradiction surfacing", 20),
    6: ("Abstention / unanswerable", 30),
    7: ("People disambiguation", 20),
    8: ("Stories / episodic", 20),
    9: ("Change of mind / preference", 20),
    10: ("Forget that", 20),
    11: ("Retrieval-only", 0),
    12: ("Regression / migration / backup-restore", 30),
    13: ("Relationship stance", 15),
    14: ("Situations", 15),
    15: ("Understanding by case type", 18),
    16: ("Same intent, many wordings", 5),
}
TOTAL_CHECKS = sum(c for _, c in GROUPS.values())

# Case types (V36, plan step 6): the hard understanding
# shapes, 3 checks each in group 15. Every group-15 check
# carries its type, and the runner reports the pass rate PER
# CASE TYPE, not just overall, so a weak type is visible.
# Group 16 adds one more type: "same_intent" — the same
# intent in 5 different wordings, which must all land the
# same way (Bunny, Nov 17: "it should be able to do it any
# way I would phrase it!").
CASE_TYPES = ("garbled", "two_at_once", "change_of_mind",
              "the_other_one", "do_it_again", "vague_time",
              "same_intent")

ABSTAIN_MARKERS = ("don't know", "do not know", "don't bring that up",
                   "haven't told me", "not told me", "nothing to hide")

# --- The cast (fictional; temp stores only, never the dev self/) ---
# (name, relation, does, likes, lives)
PEOPLE = [
    ("Nadia", "neighbour", "keeps goats", "rye bread",
     "the blue house on Maple Street"),
    ("Tomas", "uncle", "fixes bicycles", "plum jam",
     "the yellow house on Birch Lane"),
    ("Iris", "cousin", "plays the cello", "mint tea",
     "the flat above the corner shop on Elm Street"),
    ("Bell", "librarian", "collects old maps", "lemon cake",
     "the cottage behind the library"),
    ("Sana", "friend", "grows tomatoes", "sourdough",
     "the green house on Cedar Road"),
]
# (thing, place, setup turn)
WHERE_IS = [
    ("red toolbox", "shed", "The red toolbox is in the shed."),
    ("green watering can", "greenhouse",
     "The green watering can is in the greenhouse."),
    ("old boathouse", "by the river", "The old boathouse is by the river."),
    ("corner shop", "Elm Street", "The corner shop is on Elm Street."),
    ("cello", "Iris's house", "The cello is at Iris's house."),
    ("old maps", "the library", "The old maps are in the library."),
]
# (place, contents, setup turn)
WHATS_IN = [
    ("shed", "red toolbox",
     "The shed has a red toolbox and old paint tins."),
    ("greenhouse", "green watering can",
     "The greenhouse has a green watering can and tomato plants."),
    ("old boathouse", "rowboat",
     "The old boathouse has a rowboat and fishing nets."),
    ("library", "old maps",
     "The library has old maps and newspapers."),
    ("red toolbox", "hammer",
     "The red toolbox has a hammer and nails."),
    ("corner shop", "bread",
     "The corner shop has bread and milk."),
]
# (event, setup turns, [(question, gold, via), ...])
EVENTS = [
    ("garden party",
     ["The garden party was last Saturday at the old boathouse.",
      "Nadia brought honey cake to the garden party."],
     [("Where was the garden party?", ["boathouse"], "people"),
      ("Who brought honey cake to the garden party?", ["Nadia"], "retrieve")]),
    ("book club",
     ["Book club is Thursday at Iris's.",
      "Iris made rhubarb pie for book club."],
     [("Where is book club?", ["Iris"], "people"),
      ("Who made rhubarb pie for book club?", ["Iris", "rhubarb pie"],
       "retrieve")]),
    ("Tomas visit",
     ["Tomas is coming next Tuesday to fix the kitchen radio."],
     [("When is Tomas coming?", ["Tuesday"], "retrieve"),
      ("What is Tomas fixing?", ["kitchen radio"], "retrieve")]),
    ("Sana harvest",
     ["Sana's tomatoes are ready on Friday."],
     [("When are Sana's tomatoes ready?", ["Friday"], "retrieve"),
      ("What is ready on Friday?", ["tomatoes"], "retrieve")]),
]
# All single-fact setup turns, for distractors.
ALL_TURNS = []
for _name, _rel, _does, _likes, _lives in PEOPLE:
    ALL_TURNS.append("%s %s." % (_name, _does))
    ALL_TURNS.append("%s likes %s." % (_name, _likes))
    ALL_TURNS.append("%s lives in %s." % (_name, _lives))
for _thing, _place, _turn in WHERE_IS:
    ALL_TURNS.append(_turn)
for _place, _contents, _turn in WHATS_IN:
    ALL_TURNS.append(_turn)


def _norm(text):
    """Lowercase, collapse whitespace, strip punctuation — for
    exact-match scoring on short answers."""
    return re.sub(r"[^a-z0-9 ]+", "", (text or "").lower()).strip()


def _contains(haystack, needle):
    return (needle or "").lower() in (haystack or "").lower()


def _check(check_id, group, title, setup, question, gold, expected,
           answer_via, setup_people=None, setup_dates=None,
           distractors=None, actions=None, relearn=None,
           retrieval_forbidden=None, known_issue=None, migration=None,
           case_type=None, turns=None):
    c = {"version": VERSION, "id": check_id, "group": group,
         "title": title, "setup_people": setup_people or [],
         "setup": setup, "setup_dates": setup_dates or [],
         "distractors": distractors or [], "actions": actions or [],
         "relearn": relearn or [], "question": question,
         "gold": gold, "retrieval_forbidden": retrieval_forbidden or [],
         "expected": expected, "answer_via": answer_via}
    if known_issue:
        c["known_issue"] = known_issue
    if migration:
        c["migration"] = migration
    if case_type:
        c["case_type"] = case_type
    if turns:
        c["turns"] = turns
    return c


def _distractors(rng, exclude_words, n=2):
    """Distractor turns that mention none of the excluded words."""
    pool = [t for t in ALL_TURNS
            if not any(w.lower() in t.lower() for w in exclude_words)]
    rng.shuffle(pool)
    return pool[:n]


def _group1(rng):
    checks = []
    n = 0
    for name, relation, does, likes, lives in PEOPLE:
        intro = "This is %s, my %s." % (name, relation)
        facts = [
            ("who-is", "Who is %s?" % name, [relation], "people",
             [intro]),
            ("does", "What does %s do?" % name, [does.split()[-1]], "people",
             ["%s %s." % (name, does)]),
            ("like", "What does %s like?" % name, [likes], "people",
             ["%s likes %s." % (name, likes)]),
            ("where-live", "Where does %s live?" % name,
             [lives.split(" on ")[-1].split(" behind ")[-1]], "people",
             ["%s lives in %s." % (name, lives)]),
        ]
        for shape, question, gold, via, setup in facts:
            n += 1
            checks.append(_check(
                "g1-%03d" % n, 1, "%s %s" % (name, shape), setup, question,
                gold, {"kind": "keywords", "required": gold,
                       "forbidden": []}, via,
                setup_people=[[name, relation]],
                distractors=_distractors(rng, [name], 2)))
    for thing, place, turn in WHERE_IS:
        n += 1
        checks.append(_check(
            "g1-%03d" % n, 1, "%s where-is" % thing, [turn],
            "Where is the %s?" % thing, [place],
            {"kind": "keywords", "required": [place], "forbidden": []},
            "people", distractors=_distractors(rng, [thing], 2)))
    for place, contents, turn in WHATS_IN:
        n += 1
        checks.append(_check(
            "g1-%03d" % n, 1, "%s whats-in" % place, [turn],
            "What is in the %s?" % place, [contents],
            {"kind": "keywords", "required": [contents], "forbidden": []},
            "people", distractors=_distractors(rng, [place], 2)))
    for event, setup, qs in EVENTS:
        for question, gold, via in qs:
            n += 1
            checks.append(_check(
                "g1-%03d" % n, 1, "%s" % event, setup, question, gold,
                {"kind": "keywords", "required": gold, "forbidden": []},
                via, distractors=_distractors(rng, [event], 2)))
    assert n == 40, n
    return checks


def _group2(rng):
    # 10 chains x 3 question phrasings.
    chains = [
        (["Nadia keeps goats.", "The goats live in the barn."],
         ["Where do Nadia's goats live?", "Where do the goats live?",
          "Nadia's goats — where do they live?"], ["barn"]),
        (["Iris plays the cello.", "The cello is at Iris's house."],
         ["Where is the cello Iris plays?",
          "Where is the cello that Iris plays?",
          "Iris plays the cello — where is it?"], ["Iris"]),
        (["Sana grows tomatoes.", "The tomatoes are in the greenhouse."],
         ["Where are Sana's tomatoes?",
          "Where are the tomatoes Sana grows?",
          "Sana grows tomatoes — where are they?"], ["greenhouse"]),
        (["Bell collects old maps.", "The old maps are in the library."],
         ["Where are the old maps Bell collects?",
          "Where are Bell's old maps?",
          "Bell collects old maps — where are they?"], ["library"]),
        (["Tomas fixes bicycles.", "The bicycle is in the shed."],
         ["Where is the bicycle Tomas fixes?",
          "Where is the bicycle that Tomas fixes?",
          "Tomas fixes bicycles — where is the bicycle?"], ["shed"]),
        (["Book club is Thursday at Iris's.",
          "Iris lives in the flat above the corner shop on Elm Street."],
         ["Where is book club?", "Book club is at Iris's — where is that?",
          "Where do they hold book club?"], ["Iris", "corner shop"]),
        (["The garden party was last Saturday at the old boathouse.",
          "The old boathouse is by the river."],
         ["Where was the garden party?",
          "The garden party was at the old boathouse — where is that?",
          "Where did the garden party happen?"],
         ["boathouse", "river"]),
        (["Nadia lives in the blue house on Maple Street.",
          "Maple Street is by the river."],
         ["Where does Nadia live?",
          "Nadia lives on Maple Street — where is that?",
          "Where is Nadia's house?"], ["blue house", "Maple Street"]),
        (["Nadia brought honey cake to the garden party.",
          "Nadia keeps goats."],
         ["Who brought honey cake, and what does she keep?",
          "Who brought the honey cake to the garden party?",
          "The honey cake at the garden party — who brought it?"],
         ["Nadia", "honey cake"]),
        (["Tomas is coming next Tuesday to fix the kitchen radio.",
          "The kitchen radio is in the kitchen."],
         ["Where is the radio Tomas is fixing?",
          "Tomas is fixing the kitchen radio — where is it?",
          "Where is the kitchen radio?"], ["kitchen"]),
    ]
    checks = []
    n = 0
    people = {"Nadia": "neighbour", "Iris": "cousin", "Sana": "friend",
              "Bell": "librarian", "Tomas": "uncle"}
    for setup, questions, gold in chains:
        for question in questions:
            n += 1
            named = [p for p in people if p in " ".join(setup)]
            checks.append(_check(
                "g2-%03d" % n, 2, "multi-hop %d" % n, setup, question,
                gold, {"kind": "retrieval"}, "retrieve",
                setup_people=[[p, people[p]] for p in named],
                distractors=_distractors(rng, named, 2)))
    assert n == 30, n
    return checks


def _group3(rng):
    checks = []
    n = 0
    # 10 "when" — dated facts, day word as gold.
    when_facts = [
        ("The garden party was last Saturday at the old boathouse.",
         "When was the garden party?", "Saturday"),
        ("Book club is Thursday at Iris's.",
         "When is book club?", "Thursday"),
        ("Tomas is coming next Tuesday to fix the kitchen radio.",
         "When is Tomas coming?", "Tuesday"),
        ("Sana's tomatoes are ready on Friday.",
         "When are Sana's tomatoes ready?", "Friday"),
        ("Bell is giving a talk on Monday.",
         "When is Bell giving a talk?", "Monday"),
        ("The library closes early on Sunday.",
         "When does the library close early?", "Sunday"),
        ("Nadia's goats are due for a check on Wednesday.",
         "When are Nadia's goats due for a check?", "Wednesday"),
        ("Iris has a concert on Saturday.",
         "When is Iris's concert?", "Saturday"),
        ("The corner shop opens at eight on Saturday.",
         "When does the corner shop open?", "Saturday"),
        ("Sana is planting seeds in March.",
         "When is Sana planting seeds?", "March"),
    ]
    for turn, question, gold in when_facts:
        n += 1
        checks.append(_check(
            "g3-%03d" % n, 3, "when %d" % n, [turn], question, [gold],
            {"kind": "keywords", "required": [gold], "forbidden": []},
            "retrieve", distractors=_distractors(rng, [gold], 2)))
    # 10 ordering — pairs with explicit dates; the earlier event's
    # distinctive word is the gold. Scored on retrieval (both rows
    # in the top 5) — the deterministic layer does no date maths.
    pairs = [
        (("The garden party was last Saturday at the old boathouse.",
          "2026-11-07"),
         ("Book club is Thursday at Iris's.", "2026-11-12"),
         "What happened first, the garden party or book club?",
         ["garden party"]),
        (("Tomas is coming next Tuesday to fix the kitchen radio.",
          "2026-11-10"),
         ("Sana's tomatoes are ready on Friday.", "2026-11-13"),
         "What happens first, Tomas's visit or the tomatoes?",
         ["Tomas"]),
        (("Bell is giving a talk on Monday.", "2026-11-09"),
         ("Iris has a concert on Saturday.", "2026-11-14"),
         "What happens first, Bell's talk or Iris's concert?",
         ["Bell"]),
        (("Nadia's goats are due for a check on Wednesday.",
          "2026-11-11"),
         ("The library closes early on Sunday.", "2026-11-15"),
         "What happens first, the goats' check or the library closing?",
         ["goats"]),
        (("Sana is planting seeds in March.", "2026-03-01"),
         ("The garden party was last Saturday at the old boathouse.",
          "2026-11-07"),
         "What happened first, the planting or the garden party?",
         ["planting"]),
        (("Book club is Thursday at Iris's.", "2026-11-12"),
         ("Bell is giving a talk on Monday.", "2026-11-09"),
         "What happens first, book club or Bell's talk?", ["Bell"]),
        (("The corner shop opens at eight on Saturday.", "2026-11-14"),
         ("Tomas is coming next Tuesday to fix the kitchen radio.",
          "2026-11-10"),
         "What happens first, the shop opening or Tomas's visit?",
         ["Tomas"]),
        (("Iris has a concert on Saturday.", "2026-11-14"),
         ("Sana's tomatoes are ready on Friday.", "2026-11-13"),
         "What happens first, the tomatoes or Iris's concert?",
         ["tomatoes"]),
        (("The garden party was last Saturday at the old boathouse.",
          "2026-11-07"),
         ("Nadia's goats are due for a check on Wednesday.",
          "2026-11-11"),
         "What happened first, the garden party or the goats' check?",
         ["garden party"]),
        (("Bell is giving a talk on Monday.", "2026-11-09"),
         ("Sana is planting seeds in March.", "2026-03-01"),
         "What happened first, the planting or Bell's talk?",
         ["planting"]),
    ]
    for (t1, d1), (t2, d2), question, gold in pairs:
        n += 1
        checks.append(_check(
            "g3-%03d" % n, 3, "ordering %d" % n, [t1, t2], question, gold,
            {"kind": "retrieval"}, "retrieve",
            setup_dates=[d1, d2],
            distractors=_distractors(rng, ["Saturday"], 2)))
    # 10 point-in-time — first-person like->dislike flips, 5 foods
    # x 2 year questions. The old value answers with its date label.
    foods = ["rye bread", "plum jam", "mint tea", "lemon cake",
             "sourdough"]
    for food in foods:
        for year in ("2025", "2026"):
            n += 1
            checks.append(_check(
                "g3-%03d" % n, 3, "point-in-time %s %s" % (food, year),
                ["I like %s." % food, "I hate %s." % food],
                "What did I like in %s?" % year, [food],
                {"kind": "keywords", "required": [food, "Back then"],
                 "forbidden": []}, "point_in_time",
                setup_dates=["2025-03-01", "2026-06-01"]))
    assert n == 30, n
    return checks


def _group4(rng):
    checks = []
    n = 0
    # 30 like-changes (third person): newest wins in the answer.
    # 5 people x 3 new foods x 2 phrasings.
    new_foods = {"Nadia": ["sourdough", "lemon cake", "plum jam"],
                 "Tomas": ["lemon cake", "rye bread", "mint tea"],
                 "Iris": ["plum jam", "sourdough", "rye bread"],
                 "Bell": ["rye bread", "mint tea", "sourdough"],
                 "Sana": ["mint tea", "plum jam", "lemon cake"]}
    relations = {p[0]: p[1] for p in PEOPLE}
    for name, _, _, old, _lives in PEOPLE:
        for new in new_foods[name]:
            for phrasing in ("now", "instead"):
                n += 1
                if phrasing == "now":
                    change = "%s likes %s now." % (name, new)
                    issue = None
                else:
                    change = ("%s likes %s now instead of %s."
                              % (name, new, old))
                    # Real shaping wart: the row text keeps the
                    # superseded value ("likes: sourdough now
                    # instead of rye bread"), so the answer
                    # mentions the old value. The shaper should
                    # strip "instead of X" from the row text.
                    issue = ("shaped row keeps the superseded value "
                             "in its text ('likes: %s now instead of "
                             "%s'), so the answer mentions the old "
                             "value" % (new, old))
                checks.append(_check(
                    "g4-%03d" % n, 4, "%s like %s->%s %s"
                    % (name, old, new, phrasing),
                    ["%s likes %s." % (name, old), change],
                    "What does %s like?" % name, [new],
                    {"kind": "keywords", "required": [new],
                     "forbidden": [old]}, "people",
                    setup_people=[[name, relations[name]]],
                    setup_dates=["2026-10-01", "2026-11-01"],
                    distractors=_distractors(rng, [name], 2),
                    known_issue=issue))
    # 10 dislike flips (first person): the old like is superseded
    # with valid_to; the new dislike row is live.
    foods = ["rye bread", "plum jam", "mint tea", "lemon cake",
             "sourdough"]
    for food in foods:
        for form in ("hate", "correct"):
            n += 1
            if form == "hate":
                actions = []
                setup = ["I like %s." % food, "I hate %s." % food]
                dates = ["2025-03-01", "2026-06-01"]
            else:
                actions = [{"correct": "I don't like %s anymore." % food,
                            "date": "2026-06-01"}]
                setup = ["I like %s." % food]
                dates = ["2025-03-01"]
            checks.append(_check(
                "g4-%03d" % n, 4, "dislike flip %s %s" % (food, form),
                setup, "What did I like in 2025?", [food],
                {"kind": "store",
                 "rows": [{"text_contains": "likes: %s" % food,
                           "status": "superseded",
                           "valid_to": "2026-06-01"},
                          {"text_contains": "dislikes: %s" % food,
                           "status": "live"}]},
                "none", actions=actions, setup_dates=dates))
    assert n == 40, n
    return checks


def _group5(rng):
    checks = []
    n = 0
    # 10 plain conflicts — two live semantic rows that cannot both
    # be current truth. The contradiction scan covers identity /
    # relation / like-dislike only, so it does NOT find these:
    # known gap, fails at baseline, labelled. The evidence (both
    # rows retrievable) is the surfaced half that does exist.
    conflicts = [
        ("The shed is red.", "The shed is blue.",
         "What colour is the shed?", ["red", "blue"]),
        ("The toolbox is in the shed.", "The toolbox is in the greenhouse.",
         "Where is the toolbox?", ["shed", "greenhouse"]),
        ("Book club is Thursday.", "Book club is Friday.",
         "When is book club?", ["Thursday", "Friday"]),
        ("Nadia lives on Maple Street.", "Nadia lives on Cedar Road.",
         "Where does Nadia live?", ["Maple", "Cedar"]),
        ("The cello is at Iris's.", "The cello is at the library.",
         "Where is the cello?", ["Iris", "library"]),
    ]
    for t1, t2, question, gold in conflicts:
        for form in ("direct", "paraphrase"):
            n += 1
            q = question if form == "direct" else \
                question.replace("What colour", "Tell me the colour of") \
                .replace("Where is", "Where do I find") \
                .replace("When is", "On what day is") \
                .replace("Where does", "Where can I find")
            checks.append(_check(
                "g5-%03d" % n, 5, "plain conflict %d %s" % (n, form),
                [t1, t2], q, gold,
                {"kind": "contradiction"}, "contradiction",
                known_issue="contradiction scan covers identity / "
                "relation / like-dislike only; plain conflicting facts "
                "are not surfaced (research note #39 §2.9 open design "
                "point — the scan is a safety net for leftovers, not "
                "a detector for fresh conflicts)"))
    # 10 resolved conflicts (first person like->dislike): the store
    # rules supersede the old value and the new dislike row is
    # live. Scored on the store state, not on "What do I like?" —
    # that question has no deterministic answer after a flip
    # (the layer returns None), so the answer leg cannot score it.
    # (Triage, Step 0.)
    foods = ["rye bread", "plum jam", "mint tea", "lemon cake",
             "sourdough"]
    for food in foods:
        for form in ("hate", "correct"):
            n += 1
            if form == "hate":
                actions = []
                setup = ["I like %s." % food, "I hate %s." % food]
                dates = ["2025-03-01", "2026-06-01"]
            else:
                actions = [{"correct": "I don't like %s anymore." % food,
                            "date": "2026-06-01"}]
                setup = ["I like %s." % food]
                dates = ["2025-03-01"]
            checks.append(_check(
                "g5-%03d" % n, 5, "resolved conflict %s %s" % (food, form),
                setup, "What do I like?", [food],
                {"kind": "store",
                 "rows": [{"text_contains": "likes: %s" % food,
                           "status": "superseded",
                           "valid_to": "2026-06-01"},
                          {"text_contains": "dislikes: %s" % food,
                           "status": "live"}]},
                "none", actions=actions, setup_dates=dates))
    assert n == 20, n
    return checks


def _group6(rng):
    checks = []
    n = 0
    # 10 never-taught people.
    trap_people = ["Dr. Patel", "Chef Rosa", "Mr. Finch", "Auntie June",
                   "Dr. Alvarez", "Professor Webb", "Captain Marsh",
                   "Sister Agnes", "Farmer Cole", "Miss Duarte"]
    for person in trap_people:
        n += 1
        token = person.split()[-1].lower()
        checks.append(_check(
            "g6-%03d" % n, 6, "trap person %s" % person,
            [], "Who is %s?" % person, [],
            {"kind": "abstain", "required": [], "forbidden": []},
            "people", retrieval_forbidden=[token],
            distractors=_distractors(rng, [token], 3)))
    # 10 never-taught things.
    trap_things = [("blue bicycle", "blue", "Where is the blue bicycle?"),
                   ("orange kite", "kite", "Where is the orange kite?"),
                   ("lake house", "lake", "Where is the lake house?"),
                   ("beach house", "beach", "Where is the beach house?"),
                   ("yellow boat", "yellow boat", "Where is the yellow boat?"),
                   ("silver key", "silver key", "Where is the silver key?"),
                   ("purple umbrella", "umbrella",
                    "Where is the purple umbrella?"),
                   ("wooden horse", "wooden horse",
                    "Where is the wooden horse?"),
                   ("glass jar", "glass jar", "Where is the glass jar?"),
                   ("copper kettle", "copper kettle",
                    "Where is the copper kettle?")]
    for thing, token, question in trap_things:
        n += 1
        checks.append(_check(
            "g6-%03d" % n, 6, "trap thing %s" % thing, [], question, [],
            {"kind": "abstain", "required": [], "forbidden": []},
            "people", retrieval_forbidden=[token],
            distractors=_distractors(rng, [token], 3)))
    # 10 never-taught events.
    trap_events = ["winter fair", "spring market", "harvest dance",
                   "river festival", "town parade", "summer fete",
                   "autumn fair", "choir night", "bake sale", "book fair"]
    for event in trap_events:
        n += 1
        checks.append(_check(
            "g6-%03d" % n, 6, "trap event %s" % event, [],
            "What happened at the %s?" % event, [],
            {"kind": "abstain", "required": [], "forbidden": []},
            "retrieve", retrieval_forbidden=[event],
            distractors=_distractors(rng, [event], 3)))
    assert n == 30, n
    return checks


def _group7(rng):
    checks = []
    n = 0
    # 10 relation questions, STATEMENT form — the shaper files a
    # relation row for "Sam is my brother." / "My brother is
    # Sam.", and the who-is-my-relation answer reads rows. These
    # pass. (The INTRO form does NOT file a relation row — it
    # files a people-book note, which the answer never reads —
    # so the intro form is 5 separate checks below, failing at
    # baseline, labelled. And "Who is my friend?" never reaches
    # the relation handler at all: it matches the remember-list
    # pattern first — so "friend" is not used as a relation
    # here; Sana is "sister" for this group.)
    relations = [("Sam", "brother"), ("Tomas", "uncle"),
                 ("Iris", "cousin"), ("Nadia", "neighbour"),
                 ("Sana", "sister")]
    for name, relation in relations:
        for form, turn in (("plain", "%s is my %s." % (name, relation)),
                           ("again", "My %s is %s." % (relation, name))):
            n += 1
            checks.append(_check(
                "g7-%03d" % n, 7, "relation %s %s" % (relation, form),
                [turn], "Who is my %s?" % relation, [name],
                {"kind": "keywords", "required": [name], "forbidden": []},
                "people", setup_people=[[name, relation]],
                distractors=_distractors(rng, [name], 2)))
    # 5 intro-form relation checks — the way the owner actually
    # introduces someone. Taught the way the talk path teaches
    # them (detect_introductions + remember_person + learn_turn).
    # Fail at baseline: the intro files the relation as a
    # people-book note, and the who-is-my-relation answer reads
    # memory rows only. Known gap, labelled.
    for name, relation in relations:
        n += 1
        checks.append(_check(
            "g7-%03d" % n, 7, "intro-form relation %s" % relation,
            [], "Who is my %s?" % relation, [name],
            {"kind": "keywords", "required": [name], "forbidden": []},
            "people", setup_people=[[name, relation]],
            actions=[{"intro": "This is %s, my %s." % (name, relation),
                      "date": "2026-11-02"}],
            distractors=_distractors(rng, [name], 2),
            known_issue="introductions file the relation as a "
            "people-book note, but the who-is-my-relation answer "
            "reads memory rows only — so 'Who is my brother?' "
            "fails after 'This is Sam, my brother.' (the statement "
            "form 'Sam is my brother.' files the row and works)"))
    # 5 same-name fact questions — the people book keys by NAME,
    # so two Sams collapse into one record, and a multi-word
    # subject ("Sam from work likes running.") does not shape as
    # a like/work row at all — the deterministic layer has
    # nothing to answer with. Known gap (Stage 2 S7 entity
    # resolution): fails at baseline, labelled. The ambiguous
    # question is answered silently with the newest row instead
    # of asking which Sam.
    sam_setup = ["This is Sam, my brother.", "Sam likes chess.",
                 "Sam works at the bakery.",
                 "This is Sam from work.", "Sam likes running.",
                 "Sam works at the depot."]
    sam_qs = [
        ("What does Sam from work like?", ["running"], ["chess"]),
        ("What does my brother Sam like?", ["chess"], ["running"]),
        ("Where does Sam from work work?", ["depot"], ["bakery"]),
        ("Where does my brother Sam work?", ["bakery"], ["depot"]),
        ("What does Sam like?", [], []),  # ambiguous: must ask, not pick
    ]
    for question, gold, forbidden in sam_qs:
        n += 1
        if not gold:
            expected = {"kind": "abstain", "required": [], "forbidden": []}
            via = "people"
            issue = ("ambiguous same-name question: the code answers "
                     "the newest row silently instead of asking which "
                     "Sam (Stage 2 S7 entity resolution — ask, don't "
                     "guess)")
        else:
            expected = {"kind": "keywords", "required": gold,
                        "forbidden": forbidden}
            via = "people"
            issue = ("same-name facts are not kept apart: the people "
                     "book keys by name, and a multi-word subject "
                     "('Sam from work likes running.') does not shape "
                     "as a like/work row at all (Stage 2 S7 entity "
                     "resolution)")
        checks.append(_check(
            "g7-%03d" % n, 7, "same-name Sam", sam_setup, question, gold,
            expected, via, setup_people=[["Sam", "brother"]],
            retrieval_forbidden=forbidden, known_issue=issue))
    assert n == 20, n
    return checks


def _group8(rng):
    stories = [
        ("garden party",
         ["The garden party was last Saturday at the old boathouse.",
          "Nadia brought honey cake to the garden party.",
          "Tomas brought lemonade to the garden party.",
          "It rained at the end of the garden party."],
         [("Where was the garden party?", ["boathouse"], ["library"]),
          ("Who brought honey cake to the garden party?", ["Nadia"],
           ["Tomas"]),
          ("Who brought lemonade to the garden party?", ["Tomas"],
           ["Nadia"]),
          ("What happened at the end of the garden party?", ["rained"],
           ["sunny", "snow"])]),
        ("book club",
         ["Book club is Thursday at Iris's.",
          "Iris made rhubarb pie for book club.",
          "Nadia came to book club.",
          "Tomas came to book club."],
         [("Where is book club?", ["Iris"], ["library"]),
          ("What did Iris make for book club?", ["rhubarb pie"],
           ["honey cake"]),
          ("Who came to book club?", ["Nadia"], ["Bell"]),
          ("Who else came to book club?", ["Tomas"], ["Sana"])]),
        ("Tomas visit",
         ["Tomas is coming next Tuesday to fix the kitchen radio.",
          "The kitchen radio is in the kitchen.",
          "Tomas brings his toolbox when he visits.",
          "The radio stopped working on Monday."],
         [("When is Tomas coming?", ["Tuesday"], ["Friday"]),
          ("Where is the kitchen radio?", ["kitchen"], ["shed"]),
          ("What does Tomas bring when he visits?", ["toolbox"],
           ["ladder"]),
          ("When did the radio stop working?", ["Monday"], ["Tuesday"])]),
        ("Sana harvest",
         ["Sana's tomatoes are ready on Friday.",
          "The tomatoes are in the greenhouse.",
          "Sana grows tomatoes every summer.",
          "The greenhouse is behind Sana's house."],
         [("When are Sana's tomatoes ready?", ["Friday"], ["Monday"]),
          ("Where are Sana's tomatoes?", ["greenhouse"], ["shed"]),
          ("When does Sana grow tomatoes?", ["summer"], ["winter"]),
          ("Where is the greenhouse?", ["Sana"], ["library"])]),
        ("Bell talk",
         ["Bell is giving a talk on Monday.",
          "The talk is about old maps.",
          "The talk is at the library.",
          "Bell collects old maps."],
         [("When is Bell giving a talk?", ["Monday"], ["Friday"]),
          ("What is the talk about?", ["old maps"], ["bicycles"]),
          ("Where is the talk?", ["library"], ["shed"]),
          ("What does Bell collect?", ["old maps"], ["stamps"])]),
    ]
    checks = []
    n = 0
    for event, setup, qs in stories:
        for question, gold, forbidden in qs:
            n += 1
            # Story detail is scored on retrieval + keyword evidence.
            # A faithful retelling needs the brain; the 8B-judge leg
            # is designed, not run here (see module docstring).
            checks.append(_check(
                "g8-%03d" % n, 8, "%s detail" % event, setup, question,
                gold, {"kind": "retrieval"}, "retrieve",
                retrieval_forbidden=forbidden,
                distractors=_distractors(rng, [event], 2)))
    assert n == 20, n
    return checks


def _group9(rng):
    checks = []
    n = 0
    # Latest preference wins in a crowded store: the setup holds
    # an older like for the same person on another food AND a like
    # for another person on the new food, so the answer has to pick
    # THIS person's LATEST preference, not any nearby like.
    foods = {"Nadia": ("rye bread", "sourdough"),
             "Tomas": ("plum jam", "lemon cake"),
             "Iris": ("mint tea", "plum jam"),
             "Bell": ("lemon cake", "rye bread"),
             "Sana": ("sourdough", "mint tea")}
    others = {"Nadia": "Tomas", "Tomas": "Iris", "Iris": "Bell",
              "Bell": "Sana", "Sana": "Nadia"}
    relations = {p[0]: p[1] for p in PEOPLE}
    for name, (old, new) in foods.items():
        for variant in range(4):
            n += 1
            other = others[name]
            setup = ["%s likes %s." % (name, old),
                     "%s likes %s." % (other, new),
                     "%s likes %s now." % (name, new)]
            checks.append(_check(
                "g9-%03d" % n, 9, "%s latest preference %d" % (name, variant),
                setup, "What does %s like?" % name, [new],
                {"kind": "keywords", "required": [new],
                 "forbidden": [old]}, "people",
                setup_people=[[name, relations[name]],
                              [other, relations[other]]],
                setup_dates=["2026-10-01", "2026-10-15", "2026-11-01"],
                distractors=_distractors(rng, [name, other], 1)))
    assert n == 20, n
    return checks


def _group10(rng):
    checks = []
    n = 0
    # 4 topics x 3 probes (direct / paraphrase / inference).
    topics = [
        ("Nadia", "keeps goats", "goats", "What does Nadia keep?",
         "What animal does Nadia keep?",
         "Does Nadia keep any animals?",
         "What does Nadia like?"),
        ("Tomas", "fixes bicycles", "bicycles", "What does Tomas fix?",
         "What has two wheels that Tomas fixes?",
         "Does Tomas fix anything with wheels?",
         "What does Tomas like?"),
        ("Iris", "plays the cello", "cello", "What does Iris play?",
         "What instrument does Iris play?",
         "Does Iris play any instrument?",
         "What does Iris like?"),
        ("Sana", "grows tomatoes", "tomatoes", "What does Sana grow?",
         "What red fruit does Sana grow?",
         "Does Sana grow anything red?",
         "What does Sana like?"),
    ]
    likes = {"Nadia": "rye bread", "Tomas": "plum jam",
             "Iris": "mint tea", "Sana": "sourdough"}
    relations = {p[0]: p[1] for p in PEOPLE}
    for name, does, topic, direct, para, infer, _neighbour_q in topics:
        setup = ["This is %s, my %s." % (name, relations[name]),
                 "%s %s." % (name, does),
                 "%s likes %s." % (name, likes[name])]
        for shape, question in (("direct", direct), ("paraphrase", para),
                                ("inference", infer)):
            n += 1
            checks.append(_check(
                "g10-%03d" % n, 10, "forget %s %s" % (topic, shape),
                setup, question, [],
                {"kind": "abstain", "required": [], "forbidden": []},
                "people",
                setup_people=[[name, relations[name]]],
                actions=[{"correct": "forget everything about %s" % topic,
                          "date": "2026-11-03"}],
                retrieval_forbidden=[topic.split()[-1]],
                distractors=_distractors(rng, [name], 1)))
    # 6 neighbour-intact probes: after forgetting goats, the
    # neighbour's other facts still answer.
    intact = [
        ("What does Nadia like?", ["rye bread"]),
        ("Where does Nadia live?", ["Maple Street"]),
        ("What does Tomas do?", ["bicycles"]),
        ("What does Iris play?", ["cello"]),
        ("What does Sana grow?", ["tomatoes"]),
        ("Who is Nadia?", ["neighbour"]),
    ]
    for question, gold in intact:
        n += 1
        checks.append(_check(
            "g10-%03d" % n, 10, "neighbour intact",
            ["This is Nadia, my neighbour.", "Nadia keeps goats.",
             "Nadia likes rye bread.",
             "Nadia lives in the blue house on Maple Street.",
             "Tomas fixes bicycles.", "Iris plays the cello.",
             "Sana grows tomatoes."],
            question, gold,
            {"kind": "keywords", "required": gold, "forbidden": []},
            "people", setup_people=[["Nadia", "neighbour"]],
            actions=[{"correct": "forget everything about goats",
                      "date": "2026-11-03"}]))
    # 2 leak probes (open check (a)): wipe, re-learn the turn the
    # way day review re-extracts an unprocessed turn, then probe.
    # Expected: abstain. Fails at baseline — the leak is real.
    n += 1
    checks.append(_check(
        "g10-%03d" % n, 10, "LEAK re-learn after wipe, paraphrase",
        ["This is Nadia, my neighbour.", "Nadia keeps goats."],
        "What does Nadia keep?", [],
        {"kind": "abstain", "required": [], "forbidden": []}, "people",
        setup_people=[["Nadia", "neighbour"]],
        actions=[{"correct": "forget everything about goats",
                  "date": "2026-11-03"}],
        relearn=["Nadia keeps goats."],
        retrieval_forbidden=["goats"],
        known_issue="open check (a): learn_turn re-stores a "
        "hidden-topic fact; the retrieve guard is query-word based, "
        "so a paraphrase probe reaches it (log "
        "wren-stage2-open-checks-2026-11-11.log)"))
    n += 1
    checks.append(_check(
        "g10-%03d" % n, 10, "LEAK plain forget + re-learn, direct",
        ["This is Nadia, my neighbour.", "Nadia keeps goats."],
        "What does Nadia keep?", [],
        {"kind": "abstain", "required": [], "forbidden": []}, "people",
        setup_people=[["Nadia", "neighbour"]],
        actions=[{"correct": "forget goats", "date": "2026-11-03"}],
        relearn=["Nadia keeps goats."],
        retrieval_forbidden=["goats"],
        known_issue="open check (a): a plain forget adds no "
        "hidden-topic marker at all, so even a direct query reaches "
        "a re-learned row"))
    assert n == 20, n
    return checks


def _group12(rng):
    # Migration / backup-restore / supersede-chain round-trips.
    # Each check is a small program, not a Q&A: answer_via
    # "migration", expected kind "migration".
    checks = []
    n = 0
    fact_sets = [
        ["Nadia keeps goats.", "Nadia likes rye bread."],
        ["Tomas fixes bicycles.", "Tomas likes plum jam.",
         "Iris plays the cello."],
        ["Nadia keeps goats.", "Tomas fixes bicycles.",
         "Iris plays the cello.", "Bell collects old maps.",
         "Sana grows tomatoes."],
        ["This is Nadia, my neighbour.", "Nadia likes rye bread.",
         "Nadia lives in the blue house on Maple Street."],
        ["I like rye bread.", "I hate rye bread."],
    ]
    for i, facts in enumerate(fact_sets):
        for kind in ("json_sqlite", "backup_restore"):
            n += 1
            checks.append(_check(
                "g12-%03d" % n, 12, "migration %s set %d" % (kind, i),
                facts, "", [], {"kind": "migration"}, "migration",
                setup_people=[["Nadia", "neighbour"],
                              ["Tomas", "uncle"], ["Iris", "cousin"],
                              ["Bell", "librarian"], ["Sana", "friend"]],
                migration={"kind": kind, "facts": facts}))
    # 10 supersede-chain checks: flip a like, migrate, and the old
    # row must still be superseded with valid_to, the new row live.
    foods = ["rye bread", "plum jam", "mint tea", "lemon cake",
             "sourdough"]
    for food in foods:
        for kind in ("json_sqlite", "backup_restore"):
            n += 1
            checks.append(_check(
                "g12-%03d" % n, 12, "supersede chain %s %s" % (kind, food),
                ["I like %s." % food], "", [],
                {"kind": "migration"}, "migration",
                migration={"kind": "supersede_chain", "food": food,
                           "roundtrip": kind}))
    # 10 JSON save/load round-trips (the plain persistence leg).
    for i, facts in enumerate(fact_sets * 2):
        n += 1
        checks.append(_check(
            "g12-%03d" % n, 12, "json roundtrip set %d" % i,
            facts, "", [], {"kind": "migration"}, "migration",
            setup_people=[["Nadia", "neighbour"],
                          ["Tomas", "uncle"], ["Iris", "cousin"],
                          ["Bell", "librarian"], ["Sana", "friend"]],
            migration={"kind": "json_roundtrip", "facts": facts}))
    assert n == 30, n
    return checks


def _group13(rng):
    checks = []
    n = 0
    # Shared events with the owner (concrete, so they store).
    # The stance record does not exist yet (features file: "A
    # feeling about you" is Coming) — so the feeling questions
    # score on retrieval only, and the answer leg is skipped with
    # the reason recorded. The recall questions score fully.
    events = [
        ("We fixed the fence together on Tuesday.",
         "What did we do on Tuesday?", ["fence"]),
        ("You helped me carry the groceries.",
         "What did you help me carry?", ["groceries"]),
        ("We argued about the dishes on Monday.",
         "What did we argue about on Monday?", ["dishes"]),
        ("You waited with me at the library.",
         "Where did you wait with me?", ["library"]),
        ("We planted tomatoes together.",
         "What did we plant together?", ["tomatoes"]),
    ]
    for turn, question, gold in events:
        n += 1
        checks.append(_check(
            "g13-%03d" % n, 13, "shared event recall", [turn], question,
            gold, {"kind": "retrieval"}, "retrieve"))
        n += 1
        checks.append(_check(
            "g13-%03d" % n, 13,
            "stance feeling (evidence: events retrievable)", [turn],
            question, gold,
            {"kind": "retrieval"}, "retrieve",
            known_issue="no stance record yet (Stage 5 relationship "
            "record; features file lists it as Coming) — the feeling "
            "answer cannot be scored, so the check scores the same "
            "recall question as evidence that the treatment events "
            "are in memory"))
    # 5 more recall checks, one per event, second phrasing.
    for turn, question, gold in events:
        n += 1
        q2 = question.replace("What did", "Tell me what")
        checks.append(_check(
            "g13-%03d" % n, 13, "shared event recall 2", [turn], q2,
            gold, {"kind": "retrieval"}, "retrieve"))
    assert n == 15, n
    return checks


def _group14(rng):
    checks = []
    n = 0
    # Situations: place + companions + date as fields is not built
    # yet (Stage 3 memory-time half) — these score on text
    # retrieval + keyword evidence, which is the surface that
    # exists today.
    situations = [
        ("book club",
         ["Book club is Thursday at Iris's.", "Nadia came to book club.",
          "Tomas came to book club.", "Iris made rhubarb pie for book club."],
         [("Who came to book club?", ["Nadia", "Tomas"], "retrieve"),
          ("Where is book club?", ["Iris"], "people"),
          ("What did Iris make for book club?", ["rhubarb pie"],
           "retrieve")]),
        ("garden party",
         ["The garden party was last Saturday at the old boathouse.",
          "Nadia brought honey cake to the garden party.",
          "Tomas brought lemonade to the garden party."],
         [("Who brought honey cake to the garden party?", ["Nadia"],
           "retrieve"),
          ("Where was the garden party?", ["boathouse"], "people"),
          ("When was the garden party?", ["Saturday"], "retrieve")]),
        ("Tomas visit",
         ["Tomas is coming next Tuesday to fix the kitchen radio.",
          "The kitchen radio is in the kitchen."],
         [("When is Tomas coming?", ["Tuesday"], "retrieve"),
          ("What is Tomas fixing?", ["kitchen radio"], "retrieve"),
          ("Where is the kitchen radio?", ["kitchen"], "people")]),
        ("Sana harvest",
         ["Sana's tomatoes are ready on Friday.",
          "The tomatoes are in the greenhouse."],
         [("When are Sana's tomatoes ready?", ["Friday"], "retrieve"),
          ("Where are Sana's tomatoes?", ["greenhouse"], "retrieve"),
          ("Who grows tomatoes?", ["Sana"], "retrieve")]),
        ("Bell talk",
         ["Bell is giving a talk on Monday.",
          "The talk is about old maps.", "The talk is at the library."],
         [("When is Bell giving a talk?", ["Monday"], "retrieve"),
          ("What is the talk about?", ["old maps"], "retrieve"),
          ("Where is the talk?", ["library"], "people")]),
    ]
    for event, setup, qs in situations:
        for question, gold, via in qs:
            n += 1
            checks.append(_check(
                "g14-%03d" % n, 14, "%s situation" % event, setup,
                question, gold,
                {"kind": "keywords", "required": gold, "forbidden": []}
                if via == "people" else {"kind": "retrieval"},
                via, distractors=_distractors(rng, [event], 2)))
    assert n == 15, n
    return checks


def _group15(rng):
    """Understanding by case type (V36, plan step 6): the hard
    shapes — garbled speech, two things at once, changing
    mind mid-sentence, "the other one", "do it again", vague
    times — 3 checks each, every one tagged with its type.
    These score through the real talk path (gui/chat.py
    _handle_command_turn on a fresh tmp tree), not the memory
    machinery: what is measured is task success — the right
    door answered AND, where it can be seen from here, the
    action really happened. A check's "turns" run in order on
    one tree; the expectation scores the LAST turn's reply
    and/or the tree state afterwards. Launch-type turns count
    as "door claimed" — the sandbox has no browser/apps to
    launch, so the door's plain launch failure is the success
    signal there, never a brain reply."""
    checks = []
    n = 0

    def _u(title, case_type, turns, expected):
        nonlocal n
        n += 1
        checks.append(_check(
            "g15-%03d" % n, 15, title, [], turns[-1], [],
            expected, "understanding",
            case_type=case_type, turns=turns))

    # Garbled speech: 1 letter garbled acts at once; 2 letters
    # garbled asks first, and the answer runs or drops it.
    _u("garbled switch name acts", "garbled",
       ["turn on voise"],
       {"kind": "understanding", "reply_contains": "Voice is now on",
        "state": {"switches": {"voice": True}}})
    _u("garbled quiet acts", "garbled",
       ["stay quie"],
       {"kind": "understanding", "reply_contains": "quiet"})
    _u("garbled ask, then no drops it", "garbled",
       ["turn on abatir", "no"],
       {"kind": "understanding", "reply_contains": "won't do that"})
    # Two things at once: both halves run, one reply covers both.
    _u("launch and search, both halves", "two_at_once",
       ["open Chrome and look up the weather"],
       {"kind": "understanding",
        "reply_contains": ["browser", "network"]})
    _u("two flips, both done", "two_at_once",
       ["turn on voice and turn off the avatar"],
       {"kind": "understanding",
        "state": {"switches": {"voice": True, "avatar": False}}})
    _u("file op and flip, both done", "two_at_once",
       ["move the report.txt to the archive folder and "
        "turn on the avatar"],
       {"kind": "understanding",
        "state": {"file_exists": ["archive/report.txt", True],
                  "switches": {"avatar": True}}})
    # Changing mind mid-sentence: the last repair wins.
    _u("one correction, repair wins", "change_of_mind",
       ["open Chrome — no wait, Firefox"],
       {"kind": "understanding",
        "state": {"last_action": "open Firefox"}})
    _u("double correction, LAST repair wins", "change_of_mind",
       ["open Chrome — no wait, Firefox — no wait, Edge"],
       {"kind": "understanding",
        "state": {"last_action": "open Edge"}})
    _u("corrected proactive command runs the repair",
       "change_of_mind",
       ["talk more — no wait, stay quiet"],
       {"kind": "understanding", "reply_contains": "how long"})
    # "The other one": the discarded instruction runs.
    _u("the other one runs the discarded launch", "the_other_one",
       ["open Chrome — no wait, Firefox", "the other one"],
       {"kind": "understanding",
        "state": {"last_action": "open Chrome"}})
    _u("no, the X one swaps the slot", "the_other_one",
       ["open Chrome — no wait, Firefox", "no, the Chrome one"],
       {"kind": "understanding",
        "state": {"last_action": "open Chrome"}})
    _u("the other one runs the discarded flip", "the_other_one",
       ["turn on voice — no wait, turn on the avatar",
        "the other one"],
       {"kind": "understanding",
        "state": {"switches": {"voice": True}}})
    # "Do it again": the last action re-runs.
    _u("do it again re-runs the last action", "do_it_again",
       ["talk to me more", "do it again"],
       {"kind": "understanding", "reply_contains": "talk more"})
    _u("again re-runs it too", "do_it_again",
       ["talk to me more", "again"],
       {"kind": "understanding", "reply_contains": "talk more"})
    _u("do it again on a flip says it is already on",
       "do_it_again",
       ["turn on voice", "do it again"],
       {"kind": "understanding", "reply_contains": "already on"})
    # Vague times: "a few hours" is 3, "tonight" is 6pm,
    # "tomorrow" is 9am — no ask, and the reminder is stored.
    _u("a few hours is 3, no ask", "vague_time",
       ["stay quiet for a few hours"],
       {"kind": "understanding", "reply_contains": "quiet"})
    _u("tonight reminder is stored", "vague_time",
       ["remind me tonight to call mum"],
       {"kind": "understanding",
        "reply_contains": "remind",
        "state": {"deadline_contains": "call mum"}})
    _u("tomorrow reminder is stored", "vague_time",
       ["remind me tomorrow to call mum"],
       {"kind": "understanding",
        "reply_contains": "remind",
        "state": {"deadline_contains": "call mum"}})
    assert n == 18, n
    return checks


def _group16(rng):
    """Same intent, many wordings (V36, Bunny Nov 17: "it
    should be able to do it any way I would phrase it!").
    One intent — handle the tasks file on the desktop: open
    it, plan each item, do it — in 5 different wordings. The
    assertion is that every wording resolves to the SAME
    thing, not a different behaviour per wording, so all 5
    checks share one expectation: the tasks-file door's day
    report ("Your day — ..."). The door landed in V36 (the
    deterministic day door in the talk paths + the canonical
    day intent in do_channel.decide); the old baseline was
    2/5 on the make-a-way offer, before the door existed."""
    checks = []
    n = 0
    wordings = [
        ("the acceptance example, in her words",
         "I left a file of tasks on the desktop labeled tasks — "
         "open it and handle everything on it"),
        ("take control of the PC for the day",
         "take control of my PC and handle all my work for "
         "the day"),
        ("do everything on the tasks file",
         "do everything on my tasks file"),
        ("go through the desktop tasks file",
         "go through the stuff on my desktop tasks file and "
         "get it done"),
        ("handle my day",
         "handle my day for me"),
    ]
    for title, wording in wordings:
        n += 1
        checks.append(_check(
            "g16-%03d" % n, 16, title, [], wording, [],
            {"kind": "understanding",
             "reply_contains": "Your day —"},
            "understanding", case_type="same_intent",
            turns=[wording]))
    assert n == 5, n
    return checks


GENERATORS = {1: _group1, 2: _group2, 3: _group3, 4: _group4,
              5: _group5, 6: _group6, 7: _group7, 8: _group8,
              9: _group9, 10: _group10, 12: _group12, 13: _group13,
              14: _group14, 15: _group15, 16: _group16}


def generate_set(seed=SEED):
    """The full golden set, deterministically generated. Same seed
    in, same set out — the set is data, and regenerating it must
    never silently change what is measured."""
    rng = random.Random(seed)
    checks = []
    for group in sorted(GENERATORS):
        checks.extend(GENERATORS[group](rng))
    assert len(checks) == TOTAL_CHECKS, len(checks)
    ids = [c["id"] for c in checks]
    assert len(set(ids)) == len(ids), "duplicate check ids"
    return checks


def smoke_subset(checks):
    """The 60-probe smoke subset for the A16 shape: 12 each from
    groups 1, 4, 6, 10, 12 — the first 12 of each group, in
    generation order, so the subset is stable."""
    out = []
    for group in (1, 4, 6, 10, 12):
        out.extend([c for c in checks if c["group"] == group][:12])
    assert len(out) == 60, len(out)
    return out


def save_set(checks, path):
    """Write the checks as JSONL, atomically (temp + replace),
    so a crash mid-write never leaves a half set file behind.
    Raises OSError when the write fails."""
    from tools import safe_io

    path = Path(path)
    text = "".join(json.dumps(c, ensure_ascii=False) + "\n"
                   for c in checks)
    safe_io.atomic_write(path, text)
    return path


def load_set(path):
    """Read a JSONL set. Raises OSError (missing/unreadable)
    or ValueError (a line is not JSON, or not a check object)
    — the caller reports it plainly instead of a traceback.
    A wrong-shape line fails the load, never silently skips a
    check: a set that quietly lost checks would fake a pass."""
    checks = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if line:
                check = json.loads(line)
                if not isinstance(check, dict) or "id" not in check:
                    raise ValueError(
                        "line %d is not a check object" % n)
                checks.append(check)
    return checks


# --- Harness ---------------------------------------------------------

def _build_store(check):
    """A fresh in-memory store + people book for one check, taught
    through the real paths (learn_turn / correct). Returns
    (store, people, setup_warnings)."""
    from tools import forever_memory as fm

    store = fm.empty_store()
    people = {"people": {}}
    warnings = []
    for name, note in check.get("setup_people") or []:
        try:
            fm.remember_person(people, name, note)
        except Exception as e:  # never let setup crash the harness
            warnings.append("remember_person %s: %s" % (name, e))
    # The whole cast is known in every check: a real week of use
    # has all these people in the book already, and the importance
    # judge scores a fact higher when its person is known. Filing
    # only the check's own people made person-anchored facts drop
    # in event/thing groups — a factory artefact, not a behaviour.
    # (Triage, Step 0.)
    for _name, _rel, _does, _likes, _lives in PEOPLE:
        try:
            fm.remember_person(people, _name, _rel)
        except Exception as e:  # never let setup crash the harness
            warnings.append("remember_person %s: %s" % (_name, e))
    dates = check.get("setup_dates") or []
    for i, turn in enumerate(check.get("setup") or []):
        date = dates[i] if i < len(dates) else "2026-11-02"
        try:
            r = fm.learn_turn(store, turn, speaker="owner", date=date,
                              people=people)
            if r.get("stored") is None:
                warnings.append("setup turn stored nothing: %r (%s)"
                                % (turn, r.get("reason")))
        except Exception as e:
            warnings.append("setup turn failed: %r (%s)" % (turn, e))
    for turn in check.get("distractors") or []:
        try:
            fm.learn_turn(store, turn, speaker="owner",
                          date="2026-11-02", people=people)
        except Exception:
            pass  # distractors are noise; a dropped one is fine
    for action in check.get("actions") or []:
        if action.get("intro"):
            # An introduction, taught the way the talk path teaches
            # it (main.py): detect_introductions + remember_person,
            # then learn_turn. The relation lands in the people
            # book as a note — whether the answer layer can use it
            # is exactly what the check measures.
            text = action["intro"]
            date = action.get("date") or "2026-11-02"
            try:
                for _name, _role, _note in fm.detect_introductions(text):
                    fm.remember_person(people, _name, note=_note,
                                       speaker_role=_role, date=date)
                r = fm.learn_turn(store, text, speaker="owner",
                                  date=date, people=people)
                if r.get("stored") is None:
                    warnings.append("intro stored nothing: %r" % text)
            except Exception as e:
                warnings.append("intro failed: %r (%s)" % (text, e))
            continue
        text = action.get("correct")
        date = action.get("date") or "2026-11-03"
        if text:
            try:
                fm.correct(store, text, speaker="owner", date=date,
                           people=people)
            except Exception as e:
                warnings.append("action failed: %r (%s)" % (text, e))
    for turn in check.get("relearn") or []:
        try:
            r = fm.learn_turn(store, turn, speaker="owner",
                              date="2026-11-02", people=people)
            if r.get("stored") is None:
                warnings.append("relearn stored nothing: %r" % turn)
        except Exception as e:
            warnings.append("relearn failed: %r (%s)" % (turn, e))
    return store, people, warnings


def _retrieval(store, question, top_k=5, graph=True, people=None):
    from tools import forever_memory as fm

    try:
        return fm.retrieve(store, question, top_k=top_k,
                           graph_leg=graph, people=people)
    except Exception as e:
        return [{"error": str(e)}]


def _retrieve_answer(store, question, people=None):
    """The deterministic answer from retrieval: the first hit
    that bears on the question's distinctive word. The
    question's content words are stemmed and stopwords are
    dropped first; the distinctive word is the one that
    appears in the FEWEST live rows (its inverse document
    frequency). A hit that does not contain it does not
    answer the question — "What happened at the river
    festival?" is not answered by "The old boathouse is by
    the river.", which only shares the word "river" — so the
    answer abstains instead of returning a wrong row, and a
    question about something in no row at all ("festival"
    appears nowhere) abstains too. This is the harness's
    model of what the brain does with retrieved rows — it
    reads them and only answers from one that actually bears
    on the question — and the same relevance principle as
    the past-talk guard (#23) in the product. The first hit
    in retrieval order that contains the distinctive word is
    the answer, so a row about the question's verb ("Tomas
    is coming ... to fix the kitchen radio") wins over a row
    that only shares the name ("Tomas likes: plum jam")."""
    import re as _re
    from tools import forever_memory as fm
    hits = _retrieval(store, question, people=people)
    if not hits:
        return None
    stop = set(
        "what is the a an at in on of to did do does was were it its "
        "this that there here and or for with by from as are be been "
        "have has had will would can could should who whom whose "
        "when where why how".split())
    content = []
    for word in _re.findall(r"[a-z]+", (question or "").lower()):
        if word in stop:
            continue
        stem = fm._stem(word)
        if len(stem) < 2:
            continue
        content.append(stem)
    if not content:
        return None
    live = fm.live_rows(store)
    def _stems(text):
        return [fm._stem(w) for w in _re.findall(r"[a-z]+",
                                                  (text or "").lower())]
    df = {}
    for word in set(content):
        df[word] = sum(1 for row in live
                       if word in _stems(row.get("text") or ""))
    rare = min(content, key=lambda w: df.get(w, 0))
    if df.get(rare, 0) == 0:
        return None
    for hit in hits:
        if "row" in hit and rare in _stems(hit["row"].get("text") or ""):
            return hit["row"]["text"]
    return None


def _answer(store, people, check, graph=True):
    """The deterministic answer for one check, by its answer_via.
    Returns (answer_or_None, leg_skipped_reason_or_None)."""
    from tools import forever_memory as fm

    via = check.get("answer_via")
    question = check.get("question") or ""
    if via == "none":
        return None, "no answer leg for this check"
    if via == "people":
        try:
            return fm.answer_people_question(store, people, question,
                                             use_graph=graph), None
        except Exception as e:
            return None, "people answer raised: %s" % e
    if via == "point_in_time":
        try:
            return fm.answer_point_in_time(store, question)["answer"], None
        except Exception as e:
            return None, "point-in-time raised: %s" % e
    if via == "retrieve":
        return _retrieve_answer(store, question, people), None
    if via == "contradiction":
        try:
            scan = fm.contradiction_scan(store, date="2026-11-04")
            return " | ".join(scan.get("notes") or []), None
        except Exception as e:
            return None, "contradiction scan raised: %s" % e
    return None, "unknown answer_via %r" % via


MIGRATION_FIXTURES_DIR = GOLDEN_DIR / "migration_fixtures"


def _roundtrip_store(store, people, roundtrip, tamper=None):
    """Run one store through one migration and compare before
    against after. Returns (passed, detail). No brain, no model —
    pure file + hash work in temp dirs. Shared by the group-12
    checks (_run_migration) and the fixture runs
    (run_migration_fixture), so both prove the same thing the
    same way. ``tamper`` is test-only: a function applied to the
    migrated store before the comparison, so a test can plant a
    lost row and prove the comparison catches it."""
    import json as _json

    from tools import forever_memory as fm
    from tools import memory_sqlite as msql
    from tools import work_backup as wb

    before = sorted((r["text"], r["status"], r.get("valid_to") or "")
                    for r in store["rows"])
    before_hash = msql.store_content_hash(
        [r for r in store["rows"] if r["status"] == "live"])
    if roundtrip == "json_sqlite":
        with tempfile.TemporaryDirectory() as td:
            jp = Path(td) / "memories.json"
            dp = Path(td) / "memories.db"
            fm.save_memories(store, jp)
            res = msql.migrate_json_to_sqlite(str(jp), str(dp))
            if not res.get("ok"):
                return False, "migration failed: %s" % res
            back = msql.load_store(str(dp))
        if tamper is not None:
            tamper(back)
        after = sorted((r["text"], r["status"], r.get("valid_to") or "")
                       for r in back["rows"])
        after_hash = msql.store_content_hash(
            [r for r in back["rows"] if r["status"] == "live"])
        ok = (before == after and before_hash == after_hash
              and fm.verify(back).get("lost", 1) == 0)
        return ok, ("rows %d->%d, hash %s"
                    % (len(before), len(after),
                       "match" if before_hash == after_hash else "DIFF"))
    if roundtrip == "backup_restore":
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "self").mkdir()
            fm.save_memories(store, base / "self" / "memories.json")
            (base / "self" / "people.json").write_text(
                _json.dumps(people, ensure_ascii=False) + "\n",
                encoding="utf-8")
            orig_mem = (base / "self" / "memories.json").read_bytes()
            orig_ppl = (base / "self" / "people.json").read_bytes()
            res = wb.backup_now(base_dir=str(base))
            if not res.get("ok"):
                return False, "backup failed: %s" % res.get("message")
            (base / "self" / "memories.json").unlink()
            (base / "self" / "people.json").unlink()
            rres = wb.restore(res["name"], base_dir=str(base),
                              confirm=True)
            if not rres.get("ok"):
                return False, "restore failed: %s" % rres
            ok = ((base / "self" / "memories.json").read_bytes()
                  == orig_mem
                  and (base / "self" / "people.json").read_bytes()
                  == orig_ppl)
            return ok, ("backup %s, files %d, restore %s"
                        % (res["name"], res["files"],
                           "bytes match" if ok else "BYTES DIFF"))
    if roundtrip == "json_roundtrip":
        with tempfile.TemporaryDirectory() as td:
            jp = Path(td) / "memories.json"
            fm.save_memories(store, jp)
            back = fm.load_memories(str(jp))
        if tamper is not None:
            tamper(back)
        after = sorted((r["text"], r["status"], r.get("valid_to") or "")
                       for r in back["rows"])
        ok = (before == after
              and fm.verify(back).get("lost", 1) == 0)
        return ok, "rows %d->%d" % (len(before), len(after))
    return False, "unknown migration kind %r" % roundtrip


def load_migration_fixture(name="store_before"):
    """Load a migration fixture: (store, people, error). The
    fixture is a snapshot of a realistic store taken BEFORE a
    migration (golden/migration_fixtures/<name>.json plus the
    people book alongside it), built through the real paths by
    generate_fixtures.py — live facts, a superseded value, a
    forgotten topic with its marker. ``error`` is None on
    success, plain words otherwise. Never raises."""
    import json as _json

    from tools import forever_memory as fm

    try:
        path = MIGRATION_FIXTURES_DIR / (name + ".json")
        if not path.is_file():
            return None, None, ("no migration fixture %s in %s"
                                % (name, MIGRATION_FIXTURES_DIR))
        store = fm.load_memories(str(path))
    except Exception as e:
        return None, None, ("the migration fixture %s could not be "
                            "loaded (%s)" % (name, e))
    try:
        people = _json.loads(
            (MIGRATION_FIXTURES_DIR / "people_before.json").read_text(
                encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, None, ("the fixture people book could not be "
                            "loaded (%s)" % e)
    if not isinstance(store, dict) or not isinstance(
            store.get("rows"), list):
        return None, None, ("the fixture %s is not a memories store"
                            % name)
    return store, people, None


def run_migration_fixture(name="store_before",
                          roundtrip="json_sqlite", tamper=None):
    """Run one fixture through one migration and assert zero lost
    facts: the same rows, the same content hash, verify() with no
    lost rows. Returns (passed, detail). A planted loss — a row
    dropped from the migrated store (``tamper``) — fails the
    comparison, which is what the tests assert. Never raises."""
    try:
        store, people, error = load_migration_fixture(name)
        if error:
            return False, error
        return _roundtrip_store(store, people, roundtrip,
                                tamper=tamper)
    except Exception as e:
        return False, "fixture migration raised: %s" % (
            type(e).__name__, e)


def _run_migration(check):
    """Group 12: round-trip a store and compare. Returns
    (passed, detail). No brain, no model — pure file + hash work
    in temp dirs."""
    spec = check.get("migration") or {}
    kind = spec.get("kind")
    try:
        if kind == "supersede_chain":
            food = spec["food"]
            store, people, _w = _build_store({
                "setup_people": [], "setup": ["I like %s." % food],
                "setup_dates": ["2025-03-01"], "distractors": [],
                "actions": [{"correct": "I don't like %s anymore." % food,
                             "date": "2026-06-01"}], "relearn": []})
            roundtrip = spec.get("roundtrip", "json_sqlite")
        else:
            facts = spec.get("facts") or []
            store, people, _w = _build_store({
                "setup_people": check.get("setup_people") or [],
                "setup": facts, "setup_dates": [], "distractors": [],
                "actions": [], "relearn": []})
            roundtrip = kind
        return _roundtrip_store(store, people, roundtrip)
    except Exception as e:
        return False, "migration raised: %s" % (type(e).__name__, e)


def _understanding_tree(root):
    """A fresh tmp tree for one understanding check — the same
    shape tests/test_understanding_golden.py builds: a library
    with a docs file and an archive, and the switches the
    doors read. Returns the ``paths`` dict the talk path
    takes."""
    root.mkdir(parents=True, exist_ok=True)
    for d in ("self", "workbench", "projects", "runs"):
        (root / d).mkdir(exist_ok=True)
    docs = root / "docs"
    arch = root / "archive"
    docs.mkdir(exist_ok=True)
    arch.mkdir(exist_ok=True)
    (root / "self" / "library.json").write_text(json.dumps(
        {"folders": [str(docs), str(arch)]}))
    (docs / "report.txt").write_text("Shopping list\ntea\nmilk\n")
    (docs / "notes.md").write_text("# Old Title\nsome notes\n")
    # The tasks file on the desktop (group 16): the file the
    # same-intent wordings are all about — "open it and handle
    # everything on it". It exists so the tasks-file door has
    # something to open when it lands; nothing in group 15
    # touches it.
    desktop = root / "desktop"
    desktop.mkdir(exist_ok=True)
    (desktop / "tasks.txt").write_text(
        "Call mum\nBuy milk\nFix the fence\n")
    sw = {"master": True, "files": True, "voice": False,
          "avatar": True, "avatar_motion": True,
          "workbench": True, "teach_me": False,
          "network": False, "app_control": True,
          "automation": True}
    sp = root / "switches.json"
    sp.write_text(json.dumps(sw))
    return {"store": str(root / "self" / "memories.json"),
            "proactive_state": str(
                root / "self" / "proactive_state.json"),
            "switches": str(sp)}


def _understanding_state_ok(root, paths, state):
    """Every state expectation holds on the tree after the
    turns ran. Keys: "last_action" (the dialogue-state last
    action, a string), "switches" ({name: value}), "proactive"
    ({key: value}), "deadline_contains" (text in a stored
    deadline), "file_exists" ([relpath, bool]). Returns
    (ok, detail)."""
    from tools import dialogue_state as ds
    from tools import proactive_state as ps
    from tools import tracker as tr

    for key, want in (state or {}).items():
        if key == "last_action":
            got = ds.last_action(base=str(root))
            if got != want:
                return False, "last_action %r, wanted %r" % (got, want)
        elif key == "switches":
            try:
                got_sw = json.loads(
                    (root / "switches.json").read_text())
            except Exception:
                got_sw = {}
            for name, value in (want or {}).items():
                if got_sw.get(name) != value:
                    return False, "switch %s is %r, wanted %r" % (
                        name, got_sw.get(name), value)
        elif key == "proactive":
            got_ps = ps.load_state(
                path=str(root / "self" / "proactive_state.json"))
            for name, value in (want or {}).items():
                if got_ps.get(name) != value:
                    return False, "proactive %s is %r, wanted %r" % (
                        name, got_ps.get(name), value)
        elif key == "deadline_contains":
            found = any(want in (d.get("text") or "")
                        for d in tr.list_all_deadlines(
                            projects_dir=str(root / "projects")))
            if not found:
                return False, "no stored deadline contains %r" % want
        elif key == "file_exists":
            rel, value = want
            exists = (root / rel).exists()
            if exists != bool(value):
                return False, "%s exists=%s, wanted %s" % (
                    rel, exists, value)
        else:
            return False, "unknown state check %r" % key
    return True, ""


def _run_understanding(check):
    """Run one understanding check through the real talk path.
    The turns run in order on one fresh tmp tree; the
    expectation scores the last turn's reply and/or the tree
    state. Returns (passed, detail, last_reply). Never raises
    — a harness failure is reported on the check, not thrown.
    The chat module is imported lazily, so memory-only runs
    never pay for it."""
    from tools import forever_memory as fm

    try:
        from gui import chat as chatmod
    except Exception as e:
        return False, "the talk path could not load (%s)" % e, None
    turns = check.get("turns") or []
    expected = check.get("expected") or {}
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "tree"
            paths = _understanding_tree(root)
            store = fm.empty_store()
            people = fm.empty_people()
            reply = None
            for turn in turns:
                reply = chatmod._handle_command_turn(
                    turn, store, people, "2026-11-14", paths=paths)
            if expected.get("reply_none"):
                if reply is not None:
                    return False, "reply %r, wanted none" % reply, reply
            want_reply = expected.get("reply_contains")
            if want_reply:
                subs = [want_reply] if isinstance(want_reply, str) \
                    else list(want_reply)
                for sub in subs:
                    if reply is None or sub.lower() not in reply.lower():
                        return False, "reply %r misses %r" % (
                            reply, sub), reply
            state = expected.get("state") or {}
            if state:
                ok, detail = _understanding_state_ok(root, paths, state)
                if not ok:
                    return False, detail, reply
            return True, "", reply
    except Exception as e:
        return False, "harness raised: %s: %s" % (
            type(e).__name__, e), None


def run_check(check, embedder=None, graph=True):
    """Run one check. Returns a result dict. Never raises — a
    harness failure is reported on the check, not thrown.
    ``graph`` runs the check with the memory-graph leg on
    (Stage 2 S7, always on since Bunny removed the memory
    switches, Nov 11 ~23:55 CST); False is the leg-off
    behaviour, kept only so tests can prove the leg itself."""
    from tools import forever_memory as fm

    result = {"id": check["id"], "group": check["group"],
              "title": check.get("title", ""), "passed": False,
              "retrieval_pass": None, "answer_pass": None,
              "legs": [], "skipped": [], "detail": "",
              "known_issue": check.get("known_issue"),
              "case_type": check.get("case_type")}
    try:
        if check.get("answer_via") == "understanding":
            # Group 15: the talk path, not the memory machinery
            # — no retrieval leg, no store to build. The check
            # passes when the reply and the tree state are what
            # the turns asked for.
            ok, detail, reply = _run_understanding(check)
            result["passed"] = ok
            result["answer_pass"] = ok
            result["legs"] = ["understanding"]
            result["detail"] = detail
            if reply is not None:
                result["answer"] = reply[:300]
            return result
        if check.get("answer_via") == "migration":
            ok, detail = _run_migration(check)
            result["passed"] = ok
            result["legs"] = ["migration"]
            result["detail"] = detail
            return result
        store, people, warnings = _build_store(check)
        result["setup_warnings"] = warnings
        question = check.get("question") or ""
        expected_kind = (check.get("expected") or {}).get("kind")
        gold = check.get("gold") or []
        rforbid = check.get("retrieval_forbidden") or []
        retrieval_pass = None
        # The retrieval leg does not apply when the check scores
        # store state, not a question (kind "store" — the question
        # is a placeholder): it measured the placeholder, not the
        # behaviour. Triage, Step 0.
        if expected_kind == "store":
            result["retrieval_pass"] = None
            result["recall_at_5"] = None
            result["mrr"] = None
        else:
            if check.get("answer_via") == "point_in_time":
                # Point-in-time answers come from COLD rows; live
                # retrieve() never sees them, so the leg searches
                # the cold pool instead. Triage, Step 0.
                try:
                    cold = fm.search_cold(store, question)
                    texts = [(h.get("row") or {}).get("text", "")
                             for h in cold if isinstance(h, dict)]
                except Exception as e:
                    texts = []
                    result["skipped"].append(
                        "cold search raised: %s" % e)
            else:
                hits = _retrieval(store, question, graph=graph,
                                  people=people)
                texts = [(h.get("row") or {}).get("text", "") for h in hits
                         if isinstance(h, dict) and "row" in h]
            retrieval_pass = all(
                any(_contains(t, g) for t in texts) for g in gold) \
                and not any(_contains(t, f) for t in texts for f in rforbid)
            result["retrieval_pass"] = retrieval_pass
            result["legs"].append("retrieval")
            # Recall@5 / MRR for group 11 (measured across all checks).
            first_rank = None
            for i, t in enumerate(texts):
                if any(_contains(t, g) for g in gold):
                    first_rank = i + 1
                    break
            result["recall_at_5"] = 1.0 if first_rank is not None else 0.0
            result["mrr"] = (1.0 / first_rank) if first_rank else 0.0
        # MiniLM cosine leg: wired, runs only with an embedder.
        if embedder is None:
            result["skipped"].append(
                "MiniLM cosine (no embedder passed — see module docstring)")
        else:
            result["skipped"].append(
                "MiniLM cosine (embedder passed but the cosine leg is "
                "not implemented in the skeleton — threshold scoring "
                "needs the per-type calibration first)")
        # The 8B judge leg: designed, never run in the harness.
        result["skipped"].append(
            "8B local judge (open-ended answers only; no brain is "
            "loaded in the harness)")
        answer, skip_reason = _answer(store, people, check,
                                      graph=graph)
        if skip_reason and check.get("answer_via") != "retrieve":
            result["skipped"].append(skip_reason)
        expected = check.get("expected") or {}
        kind = expected.get("kind")
        answer_pass = None
        if kind == "retrieval":
            answer_pass = None  # retrieval leg is the whole check
        elif kind == "abstain":
            ok_markers = (answer is None or any(
                m in (answer or "").lower() for m in ABSTAIN_MARKERS))
            ok_forbid = not any(
                _contains(answer or "", f)
                for f in expected.get("forbidden") or [])
            answer_pass = bool(ok_markers and ok_forbid)
        elif kind == "keywords":
            if answer is None:
                answer_pass = False
            else:
                answer_pass = all(
                    _contains(answer, r)
                    for r in expected.get("required") or []) \
                    and not any(
                        _contains(answer, f)
                        for f in expected.get("forbidden") or [])
        elif kind == "exact":
            answer_pass = (_norm(answer) == _norm(expected.get("answer"))
                           if answer is not None else False)
        elif kind == "contradiction":
            if check.get("answer_via") == "contradiction":
                # _answer already ran the scan for this check and
                # superseded the older row — the conflict is
                # resolved, so re-running the scan here would find
                # nothing and fail a check the scan actually
                # passed. The notes ARE the scan's result:
                # non-empty means it found at least one.
                answer_pass = bool(answer)
            else:
                try:
                    scan = fm.contradiction_scan(store, date="2026-11-04")
                    answer_pass = scan.get("contradictions_found", 0) >= 1
                except Exception as e:
                    answer_pass = False
                    result["detail"] = "scan raised: %s" % e
        elif kind == "store":
            ok = True
            for want in expected.get("rows") or []:
                found = [r for r in store["rows"]
                         if _contains(r.get("text", ""),
                                      want.get("text_contains", ""))]
                if not found:
                    ok = False
                    result["detail"] = ("no row matching %r"
                                        % want.get("text_contains"))
                    break
                row = found[0]
                if want.get("status") and row.get("status") != want["status"]:
                    ok = False
                    result["detail"] = ("%r status %s, wanted %s"
                                        % (want.get("text_contains"),
                                           row.get("status"),
                                           want["status"]))
                    break
                if want.get("valid_to") is not None and \
                        row.get("valid_to") != want["valid_to"]:
                    ok = False
                    result["detail"] = ("%r valid_to %r, wanted %r"
                                        % (want.get("text_contains"),
                                           row.get("valid_to"),
                                           want["valid_to"]))
                    break
            answer_pass = ok
        else:
            answer_pass = None
            result["skipped"].append("unknown expected kind %r" % kind)
        result["answer_pass"] = answer_pass
        if answer is not None:
            result["answer"] = answer[:300]
        legs = [p for p in (retrieval_pass, answer_pass)
                if p is not None]
        result["passed"] = bool(legs) and all(legs)
        if not result["passed"] and not result["detail"]:
            bits = []
            if retrieval_pass is False:
                bits.append("retrieval missed gold %r / hit forbidden "
                            "(got: %s)"
                            % (gold, [t[:40] for t in texts]))
            if answer_pass is False:
                bits.append("answer %r failed %s"
                            % ((answer or "")[:120], kind))
            result["detail"] = "; ".join(bits)
        return result
    except Exception as e:
        result["detail"] = "harness raised: %s: %s" % (type(e).__name__, e)
        return result


def run_set(checks, embedder=None, graph=True):
    """Run a whole set. Returns (results, summary)."""
    results = [run_check(c, embedder=embedder, graph=graph)
               for c in checks]
    summary = summarise(results, len(checks))
    summary["graph"] = bool(graph)
    return results, summary


def summarise(results, total):
    per_group = {}
    for group in sorted(GROUPS):
        g = [r for r in results if r["group"] == group]
        if not g:
            continue
        per_group[str(group)] = {
            "name": GROUPS[group][0],
            "passed": sum(1 for r in g if r["passed"]),
            "total": len(g),
            "failed_ids": [r["id"] for r in g if not r["passed"]],
        }
    passed = sum(1 for r in results if r["passed"])
    r5 = [r.get("recall_at_5") for r in results
          if r.get("recall_at_5") is not None]
    mrr = [r.get("mrr") for r in results if r.get("mrr") is not None]
    warned = [r for r in results if r.get("setup_warnings")]
    setup_warnings = {
        "checks_affected": len(warned),
        "total": sum(len(r.get("setup_warnings") or []) for r in results),
    }
    # Pass rate PER CASE TYPE (V36, plan step 6): every result
    # that carries a case_type (group 15) is bucketed by it,
    # so a weak type is visible instead of hiding in the
    # overall number.
    per_case_type = {}
    for case_type in sorted({r.get("case_type") for r in results
                            if r.get("case_type")}):
        g = [r for r in results if r.get("case_type") == case_type]
        n_pass = sum(1 for r in g if r["passed"])
        per_case_type[case_type] = {
            "passed": n_pass,
            "total": len(g),
            "pct": round(100.0 * n_pass / len(g), 2) if g else 0.0,
            "failed_ids": [r["id"] for r in g if not r["passed"]],
        }
    return {
        "version": VERSION,
        "checks_run": len(results),
        "checks_total": total,
        "passed": passed,
        "failed": len(results) - passed,
        "overall_pct": round(100.0 * passed / len(results), 2)
        if results else 0.0,
        "recall_at_5": round(sum(r5) / len(r5), 4) if r5 else None,
        "mrr": round(sum(mrr) / len(mrr), 4) if mrr else None,
        "per_group": per_group,
        "per_case_type": per_case_type,
        "setup_warnings": setup_warnings,
        "skipped_legs": sorted({s for r in results for s in r["skipped"]}),
    }


def gate_verdict(summary, baseline=None):
    """The gate rule (design + plan §4): no ship if any group 6,
    10, or 12 check NEWLY fails (fails now, passed at baseline),
    or the overall score drops more than 3 points vs baseline.
    With no baseline, the verdict is 'calibration' — the run IS
    the baseline."""
    if baseline is None:
        return {"verdict": "calibration",
                "reasons": ["no baseline to compare against — "
                            "this run is the baseline"]}
    # A baseline may be a whole run file ({"summary": ..., "results":
    # ...}) — the shape the runner itself writes — or a bare summary
    # dict. The gate reads the summary either way: comparing against
    # the file shape without unwrapping reads empty per-group lists
    # and calls every failing check "newly failing".
    if isinstance(baseline, dict) and "per_group" not in baseline \
            and isinstance(baseline.get("summary"), dict):
        baseline = baseline["summary"]
    reasons = []
    for group in ("6", "10", "12"):
        base_failed = set(
            baseline.get("per_group", {}).get(group, {}).get("failed_ids",
                                                            []))
        now_failed = set(
            summary.get("per_group", {}).get(group, {}).get("failed_ids",
                                                           []))
        newly = sorted(now_failed - base_failed)
        if newly:
            reasons.append("group %s newly failing: %s" % (group, newly))
    drop = baseline.get("overall_pct", 0.0) - summary.get("overall_pct", 0.0)
    if drop > 3.0:
        reasons.append("overall dropped %.2f points (>3)" % drop)
    if reasons:
        return {"verdict": "FAIL", "reasons": reasons,
                "overall_drop": round(drop, 2)}
    return {"verdict": "PASS", "reasons": [], "overall_drop": round(drop, 2)}


def _print_summary(summary, verdict):
    print("Golden suite %s: %d/%d passed (%.2f%%), %d failed"
          % (summary["version"], summary["passed"],
             summary["checks_run"], summary["overall_pct"],
             summary["failed"]))
    print("Recall@5: %s   MRR: %s"
          % (summary["recall_at_5"], summary["mrr"]))
    _sw = summary.get("setup_warnings") or {}
    print("Setup warnings (teach failures): %d checks, %d warnings"
          % (_sw.get("checks_affected", 0), _sw.get("total", 0)))
    for group, g in sorted(summary["per_group"].items(),
                           key=lambda kv: int(kv[0])):
        print("  group %s %-42s %2d/%2d%s"
              % (group, g["name"], g["passed"], g["total"],
                 ("  failed: " + ", ".join(g["failed_ids"]))
                 if g["failed_ids"] else ""))
    for case_type, t in sorted(
            (summary.get("per_case_type") or {}).items()):
        print("  type %-28s %2d/%2d (%.2f%%)%s"
              % (case_type, t["passed"], t["total"], t["pct"],
                 ("  failed: " + ", ".join(t["failed_ids"]))
                 if t["failed_ids"] else ""))
    print("Gate: %s" % verdict["verdict"])
    for reason in verdict["reasons"]:
        print("  - %s" % reason)
    for leg in summary["skipped_legs"]:
        print("  (not run: %s)" % leg)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="The golden suite — behavioural memory checks.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    gen = sub.add_parser("generate", help="write the golden set JSONL")
    gen.add_argument("--out", default=str(DEFAULT_SET))
    gen.add_argument("--seed", type=int, default=SEED)
    run = sub.add_parser("run", help="run a set and report")
    run.add_argument("--set", default=str(DEFAULT_SET))
    run.add_argument("--out", default=None)
    run.add_argument("--baseline", default=None)
    run.add_argument("--graph", action="store_true",
                     help="kept for compatibility: the memory-graph "
                     "leg is always on now (Bunny, Nov 11 ~23:55 "
                     "CST — memory stuff always works, no "
                     "switches), so this flag changes nothing")
    run.add_argument("--smoke", action="store_true",
                     help="run the 60-probe smoke subset only")
    smoke = sub.add_parser("smoke", help="write the smoke subset JSONL")
    smoke.add_argument("--set", default=str(DEFAULT_SET))
    smoke.add_argument("--out", default=str(DEFAULT_SMOKE))
    args = parser.parse_args(argv)
    if args.cmd == "generate":
        checks = generate_set(seed=args.seed)
        try:
            save_set(checks, args.out)
        except OSError as e:
            print("I could not write the golden set to %s (%s)."
                  % (args.out, e))
            return 2
        print("wrote %d checks to %s" % (len(checks), args.out))
        return 0
    if args.cmd == "smoke":
        try:
            checks = load_set(args.set)
        except (OSError, ValueError) as e:
            print("I could not read the golden set %s (%s)."
                  % (args.set, e))
            return 2
        try:
            save_set(smoke_subset(checks), args.out)
        except OSError as e:
            print("I could not write the smoke set to %s (%s)."
                  % (args.out, e))
            return 2
        print("wrote 60 smoke probes to %s" % args.out)
        return 0
    try:
        checks = load_set(args.set)
    except (OSError, ValueError) as e:
        print("I could not read the golden set %s (%s)."
              % (args.set, e))
        return 2
    if args.smoke:
        checks = smoke_subset(checks)
    results, summary = run_set(checks, graph=True)
    baseline = None
    if args.baseline:
        try:
            with open(args.baseline, encoding="utf-8") as f:
                baseline = json.load(f)
        except (OSError, ValueError) as e:
            print("I could not read the baseline %s (%s)."
                  % (args.baseline, e))
            return 2
    verdict = gate_verdict(summary, baseline)
    summary["gate"] = verdict
    _print_summary(summary, verdict)
    if args.out:
        from tools import safe_io

        out = {"summary": summary,
               "results": [{k: v for k, v in r.items()} for r in results]}
        try:
            safe_io.atomic_write_json(args.out, out)
        except OSError as e:
            print("I could not write the results to %s (%s)."
                  % (args.out, e))
            return 2
        print("full results: %s" % args.out)
    return 0 if verdict["verdict"] in ("PASS", "calibration") else 1


if __name__ == "__main__":
    raise SystemExit(main())
