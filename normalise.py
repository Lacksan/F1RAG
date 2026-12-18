"""
Normalise fia_cps_output.json (output of pdfparser.py).

Adds these fields to every record and leaves all original fields untouched:

    id                  stable row id, e.g. 2025-las-vegas-grand-prix-red-bull-001
    race_canonical      consistent race name (e.g. Sao Paulo / São Paulo)
    team_canonical      one name per team, e.g. "Red Bull", "Ferrari", "Racing Bulls"
    team_lineage        groups teams that are the same entity under a new name
                        (Sauber -> Audi)
    component_canonical casing / plural / spacing fixed component name
    component_group     primary group: front_wing, rear_wing, beam_wing, floor, ...
    component_groups    every group the component touches (e.g. "Rear Wing / Beam Wing")
    reason_clean        tidy reason string, e.g. "Performance - Flow Conditioning"
    reason_category     Performance / Circuit Specific / Reliability / Structural / Other
                        / Unspecified (the PDF gave only a bare type, no prefix)
    reason_type         primary type, e.g. "Flow Conditioning"
    reason_types        all types mentioned

Blank / incomplete rows are NOT fixed or dropped (by request); they pass through
with empty derived values where nothing can be derived.

Usage:
    python normalise.py [input.json] [output.json]
"""
import json, re, sys, unicodedata
from collections import Counter, defaultdict
from pathlib import Path

# --------------------------------------------------------------------------- #
# Teams
# --------------------------------------------------------------------------- #
# Order matters: first match wins.
TEAM_RULES = [
    ("audi",            "Audi"),
    ("sauber",          "Sauber"),
    ("cadillac",        "Cadillac"),
    ("visa cash app",   "Racing Bulls"),   # Visa Cash App RB / Racing Bulls
    ("racing bulls",    "Racing Bulls"),
    ("red bull",        "Red Bull"),
    ("ferrari",         "Ferrari"),
    ("mercedes",        "Mercedes"),
    ("mclaren",         "McLaren"),
    ("aston martin",    "Aston Martin"),
    ("alpine",          "Alpine"),
    ("williams",        "Williams"),
    ("haas",            "Haas"),
]
LINEAGE = {"Sauber": "Sauber / Audi", "Audi": "Sauber / Audi"}


def canon_team(raw):
    low = (raw or "").lower()
    for needle, name in TEAM_RULES:
        if needle in low:
            return name
    return None


# --------------------------------------------------------------------------- #
# Races
# --------------------------------------------------------------------------- #
RACE_ALIASES = {
    "sao paulo grand prix": "São Paulo Grand Prix",
    "são paulo grand prix": "São Paulo Grand Prix",
}


def canon_race(raw):
    key = (raw or "").strip().lower()
    return RACE_ALIASES.get(key, (raw or "").strip())


# --------------------------------------------------------------------------- #
# Components
# --------------------------------------------------------------------------- #
COMPONENT_ALIASES = {
    "coke / engine cover": "Coke/Engine Cover",
    "mirrors": "Mirror",
    "mirror stay": "Mirror Stay",
    "mirror stays": "Mirror Stay",
    "floor fence": "Floor Fences",
    "sidepods": "Sidepod",
    "sidepod/coke": "Sidepod / Coke",
    "tailpipe": "Exhaust Tailpipe",
    "floor edge and diffuser": "Floor Edge & Diffuser",
    "floor body / diffuser": "Floor Body & Diffuser",
    "floor leading edge devices": "Floor Leading Edge",
    "sidepod inlet / engine cover": "Sidepod Inlet / Engine Cover",
    "forward floorboard": "Forward Floorboard",
}

# (group, regex) - searched against the lower-cased canonical component.
GROUP_RULES = [
    ("front_wing",    r"front wing"),
    ("rear_wing",     r"rear wing"),
    ("beam_wing",     r"beam wing"),
    ("diffuser",      r"diffuser"),
    ("floor",         r"floor"),
    ("nose",          r"\bnose\b"),
    ("sidepod",       r"sidepod"),
    ("engine_cover",  r"coke|engine cover"),
    ("cooling",       r"cooling louvres|central air intake"),
    ("suspension",    r"suspension"),
    ("corner",        r"front corner|rear corner|front drum|rear wheel bodywork"),
    ("mirror",        r"mirror"),
    ("cockpit",       r"halo|headrest|roll hoop"),
    ("exhaust",       r"exhaust|tailpipe"),
    ("rear_end",      r"rear impact structure|rear crash structure|\btail\b"),
    ("bodywork",      r"^(front |rear )?bodywork$|chassis scoop"),
]


def build_component_canon(records):
    """Case-insensitive merge, choosing the most common spelling; then aliases."""
    variants = defaultdict(Counter)
    for r in records:
        c = re.sub(r"\s+", " ", r["component"]).strip()
        if c:
            variants[c.lower()][c] += 1
    canon = {}
    for key, cnt in variants.items():
        if key in COMPONENT_ALIASES:
            canon[key] = COMPONENT_ALIASES[key]
        else:
            # most frequent; tie -> the one with more capital letters
            canon[key] = sorted(cnt.items(),
                                key=lambda kv: (-kv[1], -sum(ch.isupper() for ch in kv[0])))[0][0]
    return canon


def component_groups(name):
    low = name.lower()
    hits = []
    for group, pat in GROUP_RULES:
        m = re.search(pat, low)
        if m:
            hits.append((m.start(), group))
    if not hits:
        return ["other"]
    hits.sort()
    out = []
    for _, g in hits:
        if g not in out:
            out.append(g)
    return out


# --------------------------------------------------------------------------- #
# Reasons
# --------------------------------------------------------------------------- #
# Matched against the reason with everything except a-z removed, which also
# repairs artefacts like "Perform a n c e - Local L o a d" and doubled text.
TYPE_RULES = [
    ("Flow Conditioning",   r"flowcondition(?:ing|s)?"),
    ("Local Load",          r"localload"),
    ("Drag Reduction",      r"dragreduction"),
    ("Drag Range",          r"dragrange|draglevel"),
    ("Balance Range",       r"balancerange"),
    ("Brake Cooling",       r"brakecooling"),
    ("Driver Cooling",      r"drivercooling"),
    ("Cooling Range",       r"coolingrange|(?<!brake)(?<!driver)cooling"),
    ("Mechanical Setup",    r"mechanicalsetup"),
    ("Local Flow Alignment", r"localflowalignment"),
    ("Correlation",         r"correlation"),
    ("Reliability",         r"reliability"),
    ("Structural Improvement", r"structuralimprovement"),
]


def parse_reason(raw):
    key = re.sub(r"[^a-z]", "", (raw or "").lower())
    if not key:
        return "", "", None, []

    hits = []
    for name, pat in TYPE_RULES:
        for m in re.finditer(pat, key):
            hits.append((m.start(), name))
    hits.sort()
    types = []
    for _, n in hits:
        if n not in types:
            types.append(n)
    # "Cooling Range" also matched inside Brake/Driver cooling? lookbehinds prevent it.

    if key.startswith("performance"):
        category = "Performance"
    elif key.startswith("circuitspecific"):
        category = "Circuit Specific"
    elif key.startswith("other"):
        category = "Other"
    elif key.startswith("reliability"):
        category = "Reliability"
    elif key.startswith("structuralimprovement"):
        category = "Structural"
    else:
        category = "Unspecified"

    # Reliability / Structural are both a category and a type; don't repeat.
    if category in ("Reliability", "Structural"):
        clean = types[0] if types else category
    elif category == "Unspecified":
        clean = " & ".join(types)
    else:
        clean = category if not types else f"{category} - {' & '.join(types)}"
    return clean, category, (types[0] if types else None), types


# --------------------------------------------------------------------------- #
# IDs
# --------------------------------------------------------------------------- #
def slug(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


# --------------------------------------------------------------------------- #
def normalise(records):
    comp_canon = build_component_canon(records)
    seq = Counter()
    out, unmapped = [], []

    for r in records:
        n = dict(r)

        team = canon_team(r["team"])
        if team is None:
            unmapped.append(r["team"])
            team = r["team"]
        n["team_canonical"] = team
        n["team_lineage"] = LINEAGE.get(team, team)

        n["race_canonical"] = canon_race(r["race"])

        comp_key = re.sub(r"\s+", " ", r["component"]).strip().lower()
        comp = comp_canon.get(comp_key, r["component"])
        n["component_canonical"] = comp
        groups = component_groups(comp) if comp else ["other"]
        n["component_group"] = groups[0]
        n["component_groups"] = groups

        clean, cat, ptype, types = parse_reason(r["reason"])
        n["reason_clean"] = clean
        n["reason_category"] = cat
        n["reason_type"] = ptype
        n["reason_types"] = types

        base = f'{r["year"]}-{slug(n["race_canonical"])}-{slug(team)}'
        seq[base] += 1
        n["id"] = f"{base}-{seq[base]:03d}"

        # put id first for readability
        out.append({"id": n.pop("id"), **n})

    ids = [r["id"] for r in out]
    assert len(ids) == len(set(ids)), "duplicate ids"
    return out, unmapped


def report(before, after, unmapped):
    print(f"records: {len(after)}")
    if unmapped:
        print("UNMAPPED TEAMS:", Counter(unmapped))
    print(f"\nteam strings {len({r['team'] for r in before})} -> "
          f"{len({r['team_canonical'] for r in after})}")
    for t, c in sorted(Counter(r["team_canonical"] for r in after).items()):
        yrs = sorted({r["year"] for r in after if r["team_canonical"] == t})
        print(f"  {t:15s} {c:4d}  {yrs}")
    print(f"\ncomponent strings {len({r['component'] for r in before})} -> "
          f"{len({r['component_canonical'] for r in after})} canonical, "
          f"{len({r['component_group'] for r in after})} groups")
    for g, c in Counter(r["component_group"] for r in after).most_common():
        print(f"  {g:14s} {c}")
    print(f"\nreason strings {len({r['reason'] for r in before})} -> "
          f"{len({r['reason_clean'] for r in after})} clean")
    for k, c in Counter(r["reason_clean"] for r in after).most_common():
        print(f"  {c:4d}  {k or '(blank)'}")


if __name__ == "__main__":
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "fia_cps_output.json")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "fia_cps_normalised.json")
    data = json.load(open(src, encoding="utf-8"))
    result, unmapped = normalise(data)
    json.dump(result, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    report(data, result, unmapped)
    print(f"\nwrote {dst}")
