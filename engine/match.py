"""The match matrix: every job scored 0-100 on six criteria, then weighted by what the person said matters most.

  cv      fit with the CV: skills it mentions, seniority and years asked, languages required
  role    how close the title is to the roles the person wants
  place   where it is, against where they want to work
  stage   startup / scale-up / corporate, against the company type they want
  pay     posted pay against their minimum (unknown = neutral)
  growth  company headcount growth over 12 months (unknown = neutral)

Preferences come from profile.json -> "preferences" (written by the app's questions); without them, sensible defaults.
"""
import re

CRITERIA = [("cv", "Fits your CV"), ("role", "Role you want"), ("place", "Where you want"),
            ("stage", "Company type"), ("pay", "Pay"), ("growth", "Company growth")]
BASE_WEIGHT = {"cv": 3, "role": 3, "place": 1.5, "stage": 1.5, "pay": 1, "growth": 1}
PRIORITY_BONUS = 2.5
STOP = {"and", "the", "for", "with", "roles", "role", "jobs", "job", "other", "junior", "senior", "entry", "level",
        "related", "general", "early", "career", "startup", "startups", "work"}
STAGE_TABLE = {
    "early": {"startup": 100, "scaleup": 70, "other": 45, "corporate": 15, "agency": 10},
    "scaleup": {"startup": 75, "scaleup": 100, "other": 45, "corporate": 30, "agency": 10},
    "startups": {"startup": 100, "scaleup": 100, "other": 50, "corporate": 20, "agency": 10},
    "any": {"startup": 80, "scaleup": 80, "other": 70, "corporate": 70, "agency": 15},
}


def prefs(P):
    p = P.get("preferences") or {}
    yrs = P.get("years_experience", 1)
    return {
        "roles": p.get("roles") or P.get("role_labels", []),
        "stage": p.get("stage") if p.get("stage") in STAGE_TABLE else "startups",
        "min_k": int(p.get("salary_min_k") or 0),
        "level": p.get("level") or ("entry" if yrs <= 2 else "experienced"),
        "priorities": [x for x in p.get("priorities", []) if x in BASE_WEIGHT][:3],
        "avoid": [w.strip().lower() for w in re.split(r"[,;\n]", p.get("avoid", "")) if len(w.strip()) > 2],
        "remote": p.get("remote", True),
    }


def weights(pr):
    w = dict(BASE_WEIGHT)
    for k in pr["priorities"]:
        w[k] += PRIORITY_BONUS
    return w


def role_stems(roles):
    """Each wanted role as a set of 5-letter word stems, so 'analytics' matches 'analyst'."""
    out = []
    for r in roles:
        words = [w for w in re.findall(r"[a-záéíóúñ]+", r.lower()) if len(w) >= 3 and w not in STOP]
        if words:
            out.append({w[:5] for w in words})
    return out


def role_score(title, desc, cat, stems):
    if cat == "Other":
        return 15
    t = {w[:5] for w in re.findall(r"[a-záéíóúñ]+", title.lower()) if len(w) >= 3}
    best = max((len(s & t) / len(s) for s in stems), default=0)
    d = desc.lower()[:3000]
    in_desc = any(all(re.search(r"\b" + re.escape(x), d) for x in s) for s in stems)
    base = {"Hybrid": 55, "Operations": 50, "Product": 50, "Developer": 30}.get(cat, 40)
    return min(100, round(base + 45 * best + (8 if in_desc else 0)))


def clamp(x):
    return max(0, min(100, round(x)))


def combine(m, w):
    return sum(m[k] * w[k] for k in m) / sum(w[k] for k in m)
