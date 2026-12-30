"""The match matrix: every job scored 0-100 on six criteria, then weighted by what the person said matters most.

  cv      fit with the CV: skills it mentions, seniority and years asked, languages required
  role    how close the title is to the roles the person wants
  place   where it is, against where they want to work
  stage   startup / scale-up / established / public sector, against the kind of employer they want
  pay     posted pay against their minimum (unknown = neutral)
  growth  company headcount growth over 12 months (unknown = neutral)

Preferences come from profile.json -> "preferences" (written by the app's questions); without them, sensible defaults.
"""

import re

CRITERIA = [
    ("cv", "Fits your CV"),
    ("role", "Role you want"),
    ("place", "Where you want"),
    ("stage", "Company type"),
    ("pay", "Pay"),
    ("growth", "Company growth"),
]
BASE_WEIGHT = {"cv": 3, "role": 3, "place": 1.5, "stage": 1.5, "pay": 1, "growth": 1}
PRIORITY_BONUS = 2.5
# what the search is for: a smaller push than the priorities the person picked themselves
GOAL_BONUS: dict[str, dict[str, float]] = {
    "income": {"cv": 1, "pay": 0.5},
    "long_term": {"stage": 1},
    "growth": {"growth": 1, "role": 0.5},
    "balance": {"place": 1},
    "first_job": {"role": 1},
    "switch": {"role": 1.5, "cv": -1},
    "salary": {"pay": 1.5},
}
LONG_SEARCH = ("3-6", "6+")  # months looking: from here on, count more on roles where the CV already fits
STOP = {
    "and",
    "the",
    "for",
    "with",
    "roles",
    "role",
    "jobs",
    "job",
    "other",
    "junior",
    "senior",
    "entry",
    "level",
    "related",
    "general",
    "early",
    "career",
    "startup",
    "startups",
    "work",
    "de",
    "del",
    "la",
    "las",
    "los",
    "el",
    "y",
    "en",
    "para",
    "et",
    "le",
    "les",
    "des",
    "du",
    "pour",
    "und",
    "der",
    "die",
    "das",
    "für",
    "im",
    "e",
    "do",
    "da",
    "dos",
    "em",
    "di",
    "per",
    "il",
    "van",
    "het",
    "voor",
}
# company types: startup, scaleup, corporate (established), public (public sector, health, education, non-profit),
# agency (recruiters), other
STAGE_TABLE = {
    "early": {"startup": 100, "scaleup": 70, "other": 45, "corporate": 15, "public": 10, "agency": 10},
    "scaleup": {"startup": 75, "scaleup": 100, "other": 45, "corporate": 30, "public": 20, "agency": 10},
    "startups": {"startup": 100, "scaleup": 100, "other": 50, "corporate": 20, "public": 15, "agency": 10},
    "established": {"startup": 40, "scaleup": 70, "other": 65, "corporate": 100, "public": 70, "agency": 15},
    "public": {"startup": 20, "scaleup": 25, "other": 55, "corporate": 45, "public": 100, "agency": 10},
    "any": {"startup": 80, "scaleup": 80, "other": 70, "corporate": 75, "public": 75, "agency": 15},
}
STAGE_LABEL = {
    "early": "early-stage startups",
    "scaleup": "scale-ups",
    "startups": "startups or scale-ups",
    "established": "established companies",
    "public": "the public sector, health, education or non-profits",
    "any": "any kind of employer",
}
# rough euros per unit, only to compare posted pay with the minimum the person gave (in their own currency)
FX = {
    "EUR": 1.0,
    "GBP": 1.17,
    "USD": 0.92,
    "CHF": 1.05,
    "SEK": 0.088,
    "NOK": 0.086,
    "DKK": 0.134,
    "PLN": 0.23,
    "CZK": 0.04,
    "HUF": 0.0025,
    "RON": 0.2,
    "CAD": 0.67,
    "AUD": 0.6,
    "NZD": 0.55,
    "MXN": 0.05,
    "BRL": 0.17,
    "ARS": 0.001,
    "CLP": 0.001,
    "COP": 0.00023,
    "PEN": 0.25,
    "INR": 0.011,
    "SGD": 0.69,
    "HKD": 0.12,
    "JPY": 0.006,
    "CNY": 0.13,
    "KRW": 0.00067,
    "AED": 0.25,
    "SAR": 0.25,
    "ZAR": 0.05,
    "TRY": 0.027,
    "ILS": 0.25,
    "PHP": 0.016,
    "IDR": 0.000057,
    "MYR": 0.2,
    "THB": 0.026,
    "NGN": 0.0006,
    "KES": 0.0071,
    "EGP": 0.019,
    "MAD": 0.093,
}
SYMBOL = {
    "€": "EUR",
    "£": "GBP",
    "$": "USD",
    "us$": "USD",
    "c$": "CAD",
    "a$": "AUD",
    "r$": "BRL",
    "₹": "INR",
    "¥": "JPY",
    "₩": "KRW",
    "zł": "PLN",
    "kr": "SEK",
    "fr.": "CHF",
    "s$": "SGD",
    "mx$": "MXN",
}
CURRENCY_OF = {
    "ES": "EUR",
    "PT": "EUR",
    "FR": "EUR",
    "DE": "EUR",
    "IT": "EUR",
    "NL": "EUR",
    "BE": "EUR",
    "IE": "EUR",
    "AT": "EUR",
    "FI": "EUR",
    "GR": "EUR",
    "LU": "EUR",
    "GB": "GBP",
    "US": "USD",
    "CH": "CHF",
    "SE": "SEK",
    "NO": "NOK",
    "DK": "DKK",
    "PL": "PLN",
    "CZ": "CZK",
    "HU": "HUF",
    "RO": "RON",
    "CA": "CAD",
    "AU": "AUD",
    "NZ": "NZD",
    "MX": "MXN",
    "BR": "BRL",
    "AR": "ARS",
    "CL": "CLP",
    "CO": "COP",
    "PE": "PEN",
    "IN": "INR",
    "SG": "SGD",
    "HK": "HKD",
    "JP": "JPY",
    "CN": "CNY",
    "KR": "KRW",
    "AE": "AED",
    "SA": "SAR",
    "ZA": "ZAR",
    "TR": "TRY",
    "IL": "ILS",
    "PH": "PHP",
    "ID": "IDR",
    "MY": "MYR",
    "TH": "THB",
    "NG": "NGN",
    "KE": "KES",
    "EG": "EGP",
    "MA": "MAD",
}


def prefs(P):
    p = P.get("preferences") or {}
    yrs = P.get("years_experience", 1)
    return {
        "roles": p.get("roles") or P.get("role_labels", []),
        "stage": p.get("stage") if p.get("stage") in STAGE_TABLE else "any",
        "goals": [g for g in p.get("goals") or [p.get("goal")] if g in GOAL_BONUS],  # one "goal" in answers from before December 2026
        "looking_for_months": p.get("months") or "",
        "work": p.get("work") or "",
        "start": p.get("start") or "",
        "min_k": int(p.get("salary_min_eur_k", p.get("salary_min_k")) or 0),
        "level": p.get("level") or ("entry" if yrs <= 2 else "experienced" if yrs <= 6 else "senior"),
        "priorities": [x for x in p.get("priorities", []) if x in BASE_WEIGHT][:3],
        "avoid": [w.strip().lower() for w in re.split(r"[,;\n]", p.get("avoid", "")) if len(w.strip()) > 2],
        "remote": p.get("remote", True),
    }


def weights(pr):
    w = dict(BASE_WEIGHT)
    for k in pr["priorities"]:
        w[k] += PRIORITY_BONUS
    bonus = [(k, x) for g in pr.get("goals", []) for k, x in GOAL_BONUS[g].items()]
    for k in w:  # two goals that ask for the same thing don't count it twice
        w[k] += max((x for c, x in bonus if c == k), key=abs, default=0)
    if pr.get("looking_for_months") in LONG_SEARCH and "switch" not in pr.get("goals", []):
        w["cv"] += 1
    return w


def role_stems(roles):
    """Each wanted role as a set of 5-letter word stems, so 'analytics' matches 'analyst'."""
    out = []
    for r in roles:
        words = [w for w in re.findall(r"[^\W\d_]+", r.lower()) if len(w) >= 3 and w not in STOP]
        if words:
            out.append({w[:5] for w in words})
    return out


def role_score(title, desc, cat, stems, strength=0):
    """strength: how exactly the role's own rule describes the title (see roles.py)."""
    if cat == "Other":
        return 15
    t = {w[:5] for w in re.findall(r"[^\W\d_]+", title.lower()) if len(w) >= 3}
    best = max((len(s & t) / len(s) for s in stems), default=0)
    best = max(best, strength)
    d = desc.lower()[:3000]
    in_desc = any(all(re.search(r"\b" + re.escape(x), d) for x in s) for s in stems)
    # a title in one of the person's own role families starts at 55; the older fixed families keep their old bases
    base = {"Hybrid": 55, "Operations": 50, "Product": 50, "Developer": 30}.get(cat, 55)
    return min(100, round(base + 45 * best + (8 if in_desc else 0)))


def clamp(x):
    return max(0, min(100, round(x)))


def combine(m, w):
    return sum(m[k] * w[k] for k in m) / sum(w[k] for k in m)
