"""The judgement steps of a radar run, done with the Claude API. Each one validates the model's answer in code.

extract   cv.pdf          -> data/profile.json, data/cv_base.json   (style measured from the PDF, not guessed)
classify  to_classify     -> shared/companies.json                  (startup / scaleup / corporate / public / agency + domain)
pick      shortlist       -> data/top15.json                        (N per area, reasons, format-preserving tailoring)
contacts  top15           -> data/outreach.json                     (optional; public info only, drafts never sent)
"""

import collections
import difflib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "shared"
NO_FACTS = "Never invent facts about the person. Use only what the CV says. If something is not in the CV, leave it out."


def load(p, default=None):
    p = Path(p)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def save(p, obj):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def obj(props, required=None):
    return {"type": "object", "properties": props, "required": required or list(props), "additionalProperties": False}


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
arr = lambda x: {"type": "array", "items": x}  # noqa: E731


# ---------------------------------------------------------------- extract
def measure_style(pdf):
    """Page size, fonts, sizes, margins and link colour, read from the PDF itself."""
    import fitz

    doc = fitz.open(pdf)
    page = doc[0]
    w, h = page.rect.width, page.rect.height
    spans = [s for b in page.get_text("dict")["blocks"] for line in b.get("lines", []) for s in line["spans"] if s["text"].strip()]
    sizes = collections.Counter(round(s["size"] * 2) / 2 for s in spans)
    body = sizes.most_common(1)[0][0]
    name = max(sizes)
    fonts = collections.Counter(
        re.sub(r"[-,](Bold|Italic|BoldItalic|Regular|Light|Medium|Semibold|It|BoldIt)\b.*", "", s["font"]).replace("MT", "").replace("PS", "") for s in spans
    )
    family = fonts.most_common(1)[0][0]
    serif = any(k in family.lower() for k in ("cambria", "times", "georgia", "garamond", "serif", "book"))
    stack = f'"{family}", ' + ("Caladea, Georgia, serif" if serif else "Carlito, Arial, sans-serif")
    colors = collections.Counter(s["color"] for s in spans if s["color"] not in (0, 0xFFFFFF))
    link = f"#{colors.most_common(1)[0][0]:06X}" if colors else "#0462C1"
    x0 = min(s["bbox"][0] for s in spans)
    x1 = max(s["bbox"][2] for s in spans)
    y0 = min(s["bbox"][1] for s in spans)
    second = sorted({round(s["bbox"][1]) for s in spans})[1:2]
    contact = next((round(s["size"] * 2) / 2 for s in spans if second and round(s["bbox"][1]) == second[0]), body)
    mm = lambda pt: round(pt / 72 * 25.4, 1)  # noqa: E731
    return {
        "font": stack,
        "page": "Letter" if abs(w - 612) < 6 and abs(h - 792) < 6 else "A4",
        "margin": f"{mm(max(y0 - 4, 14))}mm {mm(w - x1)}mm 8mm {mm(x0)}mm",
        "size_pt": body,
        "name_pt": name,
        "contact_pt": contact,
        "line": 1.25,
        "link": link,
        "pages": len(doc),
    }


CV_SCHEMA = obj(
    {
        "name": S,
        "contact": arr(obj({"text": S, "href": S})),
        "sections": arr(
            obj(
                {
                    "id": S,
                    "title": S,
                    "type": {"type": "string", "enum": ["text", "entries", "leads", "labels"]},
                    "text": S,
                    "entries": arr(
                        obj(
                            {
                                "id": S,
                                "left": S,
                                "right": S,
                                "sub": S,
                                "sub_right": S,
                                "sub_style": {"type": "string", "enum": ["bold", "bolditalic", "italic", "plain"]},
                                "bullets": arr(obj({"text": S, "right": S})),
                            }
                        )
                    ),
                    "items": arr(obj({"id": S, "lead": S, "label": S, "text": S})),
                }
            )
        ),
    }
)
CV_SYSTEM = f"""You turn a CV PDF into a structured, word-for-word copy so it can be re-rendered in the same layout.
Copy every word exactly as written, including the person's spelling, punctuation and capitalisation. Fix nothing,
except an obvious one-letter typo. {NO_FACTS}
Keep the CV's own section order and section titles exactly (same case).
Section types:
- text: a paragraph (objective, profile, summary). Put it in `text`; give it id "objective" if it is the opening summary.
- entries: jobs or education. Each entry: left = bold heading (company/school), right = what sits on the right of that line
  (place and/or dates, exactly as written), sub = the second line (role/degree), sub_right = text on the right of the
  second line, sub_style = how the second line is styled, bullets = each bullet (right = text right-aligned on that
  bullet's line, else "").
- leads: bullet lists where each bullet starts with a bold lead-in. lead = the bold part, text = the rest exactly, starting
  with the character right after the bold part (keep leading spaces/dashes). Italic phrases: wrap in <i></i>.
- labels: lines like "Languages: ...". label = the bold label including its colon, text = the rest.
Use short lowercase ids (pwc, ie, amazon, skills, languages...). The line of skills must have id "skills".
Empty strings for fields that don't apply. Contact: each part of the contact line in order; href for links and emails."""

PROFILE_SCHEMA = obj(
    {
        "name": S,
        "first_name": S,
        "looking_for": S,
        "level": S,
        "years_experience": I,
        "work_so_far": S,
        "languages": arr(S),
        "languages_label": S,
        "places_label": S,
        "role_labels": arr(S),
        "role_families": arr(obj({"name": S, "regex": S})),
        "queries_core": arr(S),
        "queries_hubs": arr(S),
        "home_country": S,
        "home_country_name": S,
        "region_label": S,
        "currency": S,
        "employer_hint": {"type": "string", "enum": ["early", "scaleup", "startups", "established", "public", "any"]},
        "locations": arr(
            obj(
                {
                    "label": S,
                    "linkedin": S,
                    "queries": {"type": "string", "enum": ["core", "hubs"]},
                    "suffix": S,
                    "bucket": {"type": "string", "enum": ["home", "europe", "remote"]},
                    "country": S,
                    "boost": I,
                }
            )
        ),
        "skills_plus": arr(obj({"regex": S, "points": I, "label": S})),
        "developer_light_only": B,
    }
)
PROFILE_SYSTEM = f"""You set up a job search from a CV, for any field and any country. {NO_FACTS}
- looking_for: one line, the kind of roles this person fits (e.g. "Intensive-care nursing roles at hospitals and
  clinics", "Mechanical design engineering roles in automotive"). level: e.g. "About 1 year of experience".
  years_experience: whole years of full-time work, the current job included, counted up to today; internships don't count.
  work_so_far: one line with every job and internship and how long each lasted, up to today, e.g. "Associate at a consulting
  firm since August 2026 (4 months), and a 2-month data internship in 2024". "None" only when the CV lists none.
- languages: ISO 639-1 codes the person can work in (fluent or better). languages_label: e.g. "Spanish, English".
- role_labels: 3-6 short role families in English. role_families: the same families, each with a Python regex
  (lowercase) that matches job TITLES of that family in the languages of the places searched, e.g.
  {{"name": "Nursing", "regex": "nurse|nursing|enfermer|infirmi|pflege|\\brn\\b"}}. Match broadly within the field,
  never across fields.
- queries_core: 10-14 LinkedIn job searches that fit the CV and seniority (junior titles when junior), in the
  language job titles use where they search (e.g. Spanish titles for Spain if that is how employers post there,
  English where English is used). queries_hubs: the best 5-6 of those for other cities.
- home_country: ISO 3166 code of the country they live in. home_country_name: its short English name.
  region_label: the wider region to look in beyond home, e.g. "Europe", "North America", "Latin America",
  "Asia-Pacific", "Middle East", "Africa". currency: ISO 4217 code of the home currency.
  employer_hint: the kind of employer the CV points to (public for public sector, health, education, non-profit;
  established for larger companies; startups when the CV is startup-heavy; any when unclear).
- locations: 4-8. The first is their home city (bucket "home", boost 8, queries "core"). One remote search in their
  region: label like "Remote EU" or "Remote US", linkedin a LinkedIn location such as "European Union" or
  "United States", suffix " remote", bucket "remote", queries "core". Skip remote for work that cannot be remote
  (most clinical, teaching, lab, site and trade work). Then 2-5 cities in their region where their languages and
  field work (bucket "europe", which means "elsewhere in the region", queries "hubs"). linkedin must be LinkedIn's own
  location string, e.g. "Madrid, Community of Madrid, Spain". country: ISO code. suffix "" and boost 0 unless said above.
- places_label: e.g. "Madrid first, then Europe's hubs and remote".
- skills_plus: 6-10 [Python regex (lowercase, matches job text), points 3-6, short label] for things this person really
  has (certifications, licences, tools, methods, specialities), strongest highest. developer_light_only: true unless
  the CV is mainly software engineering."""


def today():
    return time.strftime("%d %B %Y")


def work_text(P):
    """What Claude is told about the person's experience when it judges a job. "0 years" alone hid a job of a few months."""
    return (
        f"Today is {today()}. Whole years of full-time work on the CV: {P.get('years_experience') or 0}.\n"
        f"Jobs and internships: {P.get('work_so_far') or 'see the CV'}.\n"
        "A job or internship of some months is experience: never write that the CV shows no experience when it lists any; say what it "
        "is and how long. Never call a job an internship, nor an internship a job. Compare the CV's dates with today: a degree expected before today is most likely finished."
    )


def extract(pdir):
    from .llm import ask_json, pdf_block

    pdf = pdir / "cv.pdf"
    style = measure_style(pdf)
    if style.pop("pages") > 1:
        print("  note: the CV has more than one page; tailored CVs keep the same length")
    print("  reading the CV...")
    cv = ask_json(CV_SYSTEM, [pdf_block(pdf), {"type": "text", "text": "Make the structured copy of this CV."}], CV_SCHEMA, effort="high", label="read CV")
    cv = _clean_cv(cv)
    _add_pdf_links(pdf, cv)
    cv = {"_note": "Word-for-word copy of cv.pdf. Check it against the PDF; fix anything here, not in the tailored CVs.", "style": style, **cv}
    save(pdir / "data" / "cv_base.json", cv)
    print("  setting up the search...")
    p = ask_json(
        PROFILE_SYSTEM,
        [pdf_block(pdf), {"type": "text", "text": f"Today is {today()}. Set up the job search for this CV."}],
        PROFILE_SCHEMA,
        effort="medium",
        label="profile",
    )
    save(pdir / "data" / "profile.json", _clean_profile(p))


def _clean_cv(cv):
    for sec in cv["sections"]:
        if sec["type"] != "text":
            sec.pop("text", None)
        if sec["type"] != "entries":
            sec.pop("entries", None)
        else:
            for e in sec["entries"]:
                if e.get("sub_style") == "plain":
                    e["sub_style"] = ""
                for k in ("right", "sub", "sub_right"):
                    if not e.get(k):
                        e.pop(k, None)
                e["bullets"] = [b if b["right"] else b["text"] for b in e["bullets"]]
        if sec["type"] not in ("leads", "labels"):
            sec.pop("items", None)
        else:
            for it in sec["items"]:
                it.pop("label" if sec["type"] == "leads" else "lead", None)
    for c in cv["contact"]:
        if not c["href"]:
            c.pop("href")
    return cv


def _add_pdf_links(pdf, cv):
    """Links (LinkedIn, email, portfolio) live in the PDF's annotations, not its text: copy them onto the contact line."""
    import fitz

    page = fitz.open(pdf)[0]
    links = [(page.get_textbox(l["from"]).strip().lower(), l["uri"]) for l in page.get_links() if l.get("uri")]
    for c in cv["contact"]:
        if c.get("href"):
            continue
        t = c["text"].strip().lower()
        hit = next((u for box, u in links if box and (box == t or t in box or box in t)), None)
        if hit:
            c["href"] = hit
        elif "@" in t and " " not in t:
            c["href"] = "mailto:" + c["text"].strip()


def _clean_profile(p):
    import sys as _s

    _s.path.insert(0, str(ROOT / "engine"))
    from match import CURRENCY_OF, FX

    home = (p.pop("home_country", "") or "").upper()
    home_label = (p.pop("home_country_name", "") or "").strip()[:30] or "Home"
    region = (p.pop("region_label", "") or "").strip()[:30] or "Elsewhere"
    cur = (p.get("currency") or "").upper()
    p["currency"] = cur if cur in FX else CURRENCY_OF.get(home, "EUR")
    p["home_country"] = home
    p["skills_plus"] = [[s["regex"], s["points"], s["label"]] for s in p["skills_plus"] if _ok_regex(s["regex"])]
    p["role_families"] = [
        [f["name"][:40], f["regex"]] for f in p.get("role_families", []) if f.get("name") and _ok_regex(f.get("regex", "")) and not re.search(f["regex"], "")
    ]
    hid = re.sub(r"[^a-z]", "", home_label.lower()) or "home"
    if hid in ("europe", "remote"):
        hid = "home"
    for loc in p["locations"]:
        if loc["bucket"] == "home" or (home and loc["bucket"] == "europe" and loc.get("country", "").upper() == home):
            loc["bucket"] = hid
        for k in ("suffix", "country"):
            if not loc.get(k):
                loc.pop(k, None)
        if not loc.get("boost"):
            loc.pop("boost", None)
    p["buckets"] = [{"id": hid, "label": home_label}, {"id": "europe", "label": region}, {"id": "remote", "label": "Remote or hybrid"}]
    p["picks_per_bucket"] = 5
    return p


def _ok_regex(rx):
    try:
        re.compile(rx)
        return True
    except re.error:
        return False


# ---------------------------------------------------------------- answers from the app's questions
STAGE_LABEL = {
    "early": "early-stage startups",
    "scaleup": "scale-ups",
    "startups": "startups or scale-ups",
    "established": "established companies",
    "public": "the public sector, health, education or non-profits",
    "any": "any kind of employer",
}
LEVEL_LABEL = {
    "internship": "internships welcome",
    "entry": "entry-level",
    "experienced": "a few years' experience",
    "senior": "senior roles",
    "lead": "leading a team",
}
GOAL_LABEL = {
    "growth": "career growth",
    "long_term": "a stable, long-term job",
    "income": "an income soon",
    "balance": "a better work-life balance",
    "first_job": "their first full-time job",
    "switch": "a change of career",
    "salary": "a better salary",
}
MOST_GOALS = 3
WORK_LABEL = {
    "working": "they have a job now, so a role should be a clear step up from it",
    "between": "they are between jobs, so weigh how soon a role could start and how realistic it is",
    "studying": "they are still studying, so internships, part-time and graduate roles suit them",
}
START_LABEL = {"now": "right away", "1": "within a month", "1-3": "in one to three months", "3+": "in more than three months"}
MONTHS_LABEL = {"0-1": "less than a month", "1-3": "one to three months", "3-6": "three to six months", "6+": "more than six months"}
PICKS, MAX_ROLES, MAX_PLACES = 15, 8, 8
PRIORITY_LABEL = {
    "cv": "fit with my experience",
    "role": "the right role",
    "place": "location",
    "stage": "company type",
    "pay": "pay",
    "growth": "a fast-growing company",
}


def _fx(cur):
    sys.path.insert(0, str(ROOT / "engine"))
    from match import FX

    return FX.get(cur, 1.0)


def _texts(v, most, size):
    """A clean list of short texts from what the page sent."""
    out = [" ".join(x.split())[:size] for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []
    return list(dict.fromkeys(out))[:most]


def _one_of(v, choices, otherwise=""):
    return v if isinstance(v, str) and v in choices else otherwise


def place_of(text, suggested):
    """A search location for what they chose: "Barcelona, Spain", "Spain", or the name of a place suggested from the CV."""
    import places

    if hit := next((l for l in suggested if l["label"] == text and l["bucket"] != "remote"), None):
        code = hit.get("country") or places.country_of(hit["linkedin"])
        return {**hit, "country": code.upper()} if code else None
    first, _, last = text.rpartition(",")
    code = places.NAMES.get(places.norm(last))
    if not code:
        return None
    name = first.split(",")[0].strip()
    country = places.COUNTRY_NAME[code]
    return {"label": name or country, "linkedin": f"{name}, {country}" if name else country, "country": code, "whole": not name}


def search_places(P, a):
    """Sets P["locations"] and P["buckets"], the areas results are grouped by: the country of their first place, everywhere
    else they chose, and remote. The first place counts most."""
    import places

    suggested = P["locations_suggested"]
    chosen = [
        p
        for x in _texts([*_texts(a.get("places"), MAX_PLACES, 90), *_texts(a.get("extra_cities"), MAX_PLACES, 90)], MAX_PLACES, 90)
        if (p := place_of(x, suggested))
    ]
    chosen = chosen or [p for l in suggested if l["bucket"] != "remote" and (p := place_of(l["label"], suggested))]
    if not chosen:
        return
    mode = _one_of(a.get("mode"), ("any", "office", "remote")) or ("any" if a.get("remote", True) else "office")
    first = chosen[0]["country"]
    home = re.sub(r"[^a-z]", "", places.COUNTRY_NAME.get(first, "").lower()) or "home"
    home = "home" if home in ("europe", "remote") else home
    out, labels = [], set()
    for i, l in enumerate(chosen):
        label = l["label"] if l["label"] not in labels else f"{l['label']}, {places.COUNTRY_NAME.get(l['country'], l['country'])}"
        if label in labels:
            continue
        labels.add(label)
        out.append(
            {
                k: v
                for k, v in {**l, "label": label, "queries": "core", "bucket": home if l["country"] == first else "europe", "boost": 0 if i else 8}.items()
                if v or k == "whole"
            }
        )
    elsewhere = list(dict.fromkeys(l["country"] for l in out if l["bucket"] == "europe"))
    continent = {c: where for c, _, where, _ in places.COUNTRIES}
    buckets = [{"id": home, "label": places.COUNTRY_NAME.get(first, "Home")}]
    if elsewhere:
        buckets.append(
            {
                "id": "europe",
                "label": places.COUNTRY_NAME.get(elsewhere[0], "Elsewhere")
                if len(elsewhere) == 1
                else "Europe"
                if all(continent.get(c) == "EU" for c in elsewhere)
                else "Other countries",
            }
        )
    if mode != "office":
        areas = dict.fromkeys(l["country"] for l in out)
        remote = [
            {
                "label": f"Remote {places.COUNTRY_NAME.get(c, c)}",
                "whole": True,
                # the cities they chose there: a remote job tied to another city doesn't count. None when they chose the country
                "cities": [] if any(l.get("whole") for l in out if l["country"] == c) else [l["linkedin"] for l in out if l["country"] == c],
                "linkedin": places.COUNTRY_NAME.get(c, c),
                "queries": "core",
                "suffix": " remote",
                "bucket": "remote",
                "country": c,
            }
            for c in areas
        ]
        out, buckets = (remote, []) if mode == "remote" else (out + remote, buckets)
        buckets.append({"id": "remote", "label": "Remote" if mode == "remote" else "Remote or hybrid"})
    P["locations"], P["buckets"] = out, buckets
    P["picks_per_bucket"] = -(-PICKS // len(buckets))
    named = [l["label"] for l in chosen]
    P["places_label"] = (
        "Remote, from " + ", ".join(named[:4])
        if mode == "remote"
        else ", ".join([f"{named[0]} first" if len(named) > 1 else named[0], *named[1:5]]) + (", remote" if mode == "any" else "")
    )


def search_roles(P, chosen):
    """Sets the rules that recognise the roles they chose, and the searches: their own words, then the CV's searches for them."""
    import roles

    fam = [f for r in chosen if (f := roles.family(r, P["role_families_suggested"]))]
    from_cv = [q for q in P["queries_core_suggested"] if any(roles.belongs(q, f) for f in fam if f[2] == roles.FROM_CV) and not roles.unasked(q, fam)]
    P["role_labels"], P["role_families"] = chosen, fam
    P["queries_core"] = list(dict.fromkeys([r.lower() for r in chosen] + from_cv))[:18]
    P["queries_hubs"] = P["queries_core"][:9]


def apply_answers(pdir, a):
    """Write the person's answers into profile.json: what to search, where, and how to weigh the match matrix."""
    sys.path.insert(0, str(ROOT / "engine"))
    path = pdir / "data" / "profile.json"
    P = load(path)
    P.setdefault("locations_suggested", P["locations"])
    P.setdefault("role_suggestions", P.get("role_labels", []))
    P.setdefault("role_families_suggested", P.get("role_families", []))
    P.setdefault("queries_core_suggested", P["queries_core"])
    P.setdefault("queries_hubs_suggested", P["queries_hubs"])
    search_places(P, a)
    chosen = _texts(a.get("roles"), MAX_ROLES, 60)
    if chosen:
        search_roles(P, chosen)
    pay = a.get("salary_min_k")
    pay = int(pay) if isinstance(pay, (int, float)) and 0 < pay < 1e6 else 0
    P["preferences"] = {
        "roles": chosen or P.get("role_labels", []),
        "goals": [g for g in _texts(a.get("goals") or [a.get("goal")], MOST_GOALS, 20) if g in GOAL_LABEL],
        "months": _one_of(a.get("months"), MONTHS_LABEL),
        "work": _one_of(a.get("work"), WORK_LABEL),
        "start": _one_of(a.get("start"), START_LABEL),
        "stage": _one_of(a.get("stage"), STAGE_LABEL, "any"),
        "salary_min_k": pay,
        "currency": P.get("currency", "EUR"),
        "salary_min_eur_k": round(pay * _fx(P.get("currency", "EUR"))),
        "level": _one_of(a.get("level"), LEVEL_LABEL),
        "priorities": _texts(a.get("priorities"), 3, 20),
        "avoid": str(a.get("avoid") or "")[:300],
        "remote": any(l["bucket"] == "remote" for l in P["locations"]),
    }
    if chosen:
        names = [" ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in r.split()) for r in chosen]
        what = ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]
        where = {
            "early": " at early-stage startups",
            "scaleup": " at scale-ups",
            "startups": " at growing startups",
            "established": " at established companies",
            "public": " at public-sector, health, education and non-profit employers",
        }.get(P["preferences"]["stage"], "")
        P["looking_for"] = f"{what[0].upper() + what[1:]} roles{where}"
    save(path, P)
    return P


NAMES_SCHEMA = obj(
    {"roles": arr(obj({"role": S, "names": arr(obj({"name": S, "is": {"type": "string", "enum": ["the same job", "a wider job", "a neighbouring job"]}}))}))}
)


def name_roles(pdir):
    """A role typed in one language is advertised in several: ask the small model what employers call it in the countries
    searched ("Nurse" in Spain: "enfermera"). Kept in the profile, so each role is asked about once. Never stops a search."""
    import places
    import roles

    from .llm import SMALL_MODEL, LLMError, ask_json

    path = pdir / "data" / "profile.json"
    P = load(path)
    countries = sorted({c for l in P["locations"] if (c := (l.get("country") or "").upper())})
    where = ", ".join("the European Union" if c == "EU" else places.COUNTRY_NAME.get(c, c) for c in countries)
    known = P.setdefault("role_names", {})
    todo = [f[0] for f in P.get("role_families", []) if len(f) > 2 and f[2] == roles.EXACT and f"{f[0]} | {where}" not in known]
    if todo:
        try:
            out = ask_json(
                "For each job role, give the 2 to 8 titles employers most use for that same job in job ads in these countries, in the "
                "languages used there and in English. Titles of 1 to 4 words, without level words such as junior or senior, both genders "
                "where they differ. For each title say what it is: the same job (its ads describe the same daily work), a wider job (its ads "
                "also cover other work: operations manager for production manager) or a neighbouring job (other work in the same field). "
                "Two exact names are better than eight loose ones, and never a single generic word such as manager.",
                f"Countries: {where}\nRoles: {json.dumps(todo, ensure_ascii=False)}",
                NAMES_SCHEMA,
                effort="low",
                max_tokens=4000,
                label="role names",
                model=SMALL_MODEL,
            )
        except LLMError as e:
            print(f"  note: searching with the names you typed ({e})")
            return
        for r in out["roles"]:
            if r["role"] in todo:
                known[f"{r['role']} | {where}"] = _texts([n["name"] for n in r["names"] if n["is"] == "the same job"], 8, 50)
    P["role_families"] = [
        roles.family(f[0], terms=roles.same_job(f[0], known.get(f"{f[0]} | {where}", []))) if len(f) > 2 and f[2] == roles.EXACT else f
        for f in P.get("role_families", [])
    ]
    save(path, P)


def preferences_text(P):
    p = P.get("preferences")
    if not p:
        return ""
    bits = [
        f"Roles they want: {', '.join(p['roles'])}.",
        f"Company type: {STAGE_LABEL.get(p['stage'], p['stage'])}.",
        f"Level: {LEVEL_LABEL.get(p['level'], 'whatever suits the CV')}.",
    ]
    goals = [GOAL_LABEL[g] for g in p.get("goals") or [p.get("goal")] if g in GOAL_LABEL]
    if goals:
        bits.append(f"They are looking for {', '.join(goals)}.")
    if p.get("months"):
        bits.append(
            f"They have been looking for {MONTHS_LABEL[p['months']]}"
            + ("; favour roles they can realistically get now." if p["months"] in ("3-6", "6+") else ".")
        )
    if p.get("work"):
        bits.append(f"Right now {WORK_LABEL[p['work']]}.")
    if p.get("start"):
        bits.append(f"They can start {START_LABEL[p['start']]}.")
    if p.get("salary_min_k"):
        bits.append(
            f"Minimum pay: {p.get('currency', 'EUR')} {p['salary_min_k']}k a year (about EUR "
            f"{p.get('salary_min_eur_k', p['salary_min_k'])}k; prefer roles at or above it; unknown pay is fine)."
        )
    if p.get("priorities"):
        bits.append("What matters most to them: " + ", ".join(PRIORITY_LABEL.get(x, x) for x in p["priorities"]) + ".")
    if p.get("avoid"):
        bits.append(f"Avoid: {p['avoid']}.")
    bits.append("Open to remote." if p.get("remote") else "Not interested in remote roles.")
    return "What the person told us they want (weigh this as much as the CV):\n" + " ".join(bits)


# ---------------------------------------------------------------- classify
CLASSIFY_SCHEMA = obj(
    {
        "companies": arr(
            obj({"name": S, "type": {"type": "string", "enum": ["startup", "scaleup", "corporate", "public", "agency", "other"]}, "note": S, "domain": S})
        )
    }
)
CLASSIFY_SYSTEM = """Classify employers from job postings. type, checked in this order:
- agency: the posting company fills or staffs jobs for others: recruiters, headhunters, staffing and secondment firms,
  IT outsourcing that places its consultants at clients, job boards. Signs: "our client", "on behalf of", a name with
  careers, jobs, talent, recruitment or staffing, one company advertising unrelated roles at unnamed firms.
  A marketing, design, software or strategy consultancy hiring for its own team is not an agency.
- public: government, public hospital or health service, school or university, non-profit, foundation or NGO.
- corporate: large, listed, long-established, or part of a big group, including big consulting and service groups.
- startup: young, venture-backed, small (under about 200 people). scaleup: venture-backed and past about 200 people.
- other: only when none of these fits or the text doesn't say.
note: 2-6 words on what they do and their stage.
domain: the company's main website, only if you actually remember that exact address for this company (e.g. "embat.io").
Never build one from the name: a wrong address brings in another company's data. If in doubt, "".
Use the name exactly as given."""


def classify(pdir, limit=120):
    from .llm import SMALL_MODEL, ask_json

    todo = load(pdir / "data" / "to_classify.json", {})
    if not todo:
        print("  nothing new to classify")
        return
    names = list(todo)[:limit]
    lines = "\n".join(
        f"- {n} | guess={todo[n].get('guess')} | industry={todo[n].get('industry')} | title={todo[n].get('title')} | {todo[n].get('snippet', '')[:220]}"
        for n in names
    )
    out = ask_json(
        CLASSIFY_SYSTEM, f"Classify these {len(names)} employers:\n{lines}", CLASSIFY_SCHEMA, effort="medium", label="classify companies", model=SMALL_MODEL
    )
    cos = load(SHARED / "companies.json", {})
    for c in out["companies"]:
        if c["name"] in todo:
            rec = {"type": c["type"], "note": c["note"]}
            if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", c["domain"] or ""):
                rec["domain"] = c["domain"]
            cos[c["name"]] = {**cos.get(c["name"], {}), **rec}
    save(SHARED / "companies.json", cos)
    print(f"  classified {len(out['companies'])} companies")


# ---------------------------------------------------------------- pick
PICK_SCHEMA = obj(
    {
        "picks": arr(
            obj(
                {
                    "id": S,
                    "bucket": S,
                    "rank": I,
                    "reasons": arr(S),
                    "growth_note": S,
                    "salary_note": S,
                    "edits": arr(obj({"id": S, "text": S, "why": S})),
                    "orders": arr(obj({"list": S, "ids": arr(S)})),
                }
            )
        )
    }
)
OLD_PICK_SCHEMA = obj(
    {
        "picks": arr(
            obj(
                {
                    "id": S,
                    "bucket": S,
                    "rank": I,
                    "reasons": arr(S),
                    "growth_note": S,
                    "salary_note": S,
                    "objective": S,
                    "bullet_order": arr(obj({"entry_id": S, "order": arr(I)})),
                    "further_order": arr(S),
                    "skills": arr(S),
                }
            )
        )
    }
)

PDF_TAILORING = """- Tailoring, done on the person's own PDF, so the layout never changes. The CV is given as pieces with ids
  (paragraphs and bullets, with the list each bullet belongs to and the heading it sits under).
  orders: for any list where it helps, all of that list's ids, most relevant to this role first.
  edits: up to 4 pieces whose wording you adjust lightly to echo the posting's language. Same facts and the same
  length or shorter: keep every number, name, tool, school, company and date exactly; add no new skill, tool, claim
  or number; change only a few words (synonyms, the posting's term for something the CV already says, which point
  comes first); keep any bold lead-in like "Skills:" and keep it in the same language as the CV. The best candidates
  are the summary or objective (aim its "seeking" sentence at this kind of role) and a skills line (reorder its
  items). Leave a piece alone rather than stretch it. Edits that change facts or don't fit are dropped automatically.
  why (for each edit): under 15 words, in English, naming what in the posting this echoes, e.g. "The posting asks
  for stakeholder management". The person sees it next to the change."""
OLD_TAILORING = """- Tailoring that keeps the CV's format and wording. objective: the CV's summary/objective paragraph with AT MOST ONE
  sentence rewritten to aim at this role (usually the "seeking" sentence); every other sentence copied exactly.
  If the CV has no such paragraph, return "". bullet_order: for each experience entry id, the order to show its
  existing bullets (indexes into its bullet list, a permutation, most relevant first). further_order: ids of the
  lead-in items (further experience etc.) most relevant first, all of them. skills: the CV's own skills, most relevant
  first; you may add a skill only if that exact word appears elsewhere in the CV."""


def pick_system(per, pdf_mode=True):
    return f"""You are a careful career adviser choosing the best {PICKS} job openings for one person: about {per} per area, fewer where an area has
few good ones and more from the others instead.
{NO_FACTS}
Choose from the shortlist only, by id. One role per company across all picks. Prefer: strong fit with what the CV shows,
a level that suits the person, the kind of employer and the priorities they asked for, decent pay, languages they speak.
Work in any field and country: judge fit from the CV and the posting, not from a fixed list of job types.
must_haves was read from the ad by simple rules that misread about 1 in 15: use it to spot gaps, check it against the posting
and the CV, and between similar jobs prefer the one where the CV shows more of what is asked. A few gaps are normal.
Never pick a posting that asks for clearly more years of experience than the CV shows (someone with none is not close to
"2-3 years" or "several years"), nor one only open to students unless they study. Pick fewer rather than fill the list with those.
Never pick a posting by a recruiter, staffing firm or job board hiring for an unnamed client; a few may slip into the shortlist.
Rank 1 = best in that area. For each pick:
- reasons: exactly 3 short sentences, each tying something specific in the posting to something specific in the CV.
  Write them in English.
- growth_note: one line from the headcount data given (or "No headcount data."). salary_note: one line from the
  posting or the benchmark given; say when pay is not posted.
{PDF_TAILORING if pdf_mode else OLD_TAILORING}"""


def cv_pieces(pdir):
    """The CV as editable pieces read from the PDF itself, or None if the PDF has no usable text layer."""
    sys.path.insert(0, str(ROOT / "engine"))
    import cvdoc

    try:
        U = cvdoc.units(pdir / "cv.pdf")
    except Exception as e:  # noqa: BLE001
        print(f"  note: could not read the CV's text layer ({e}); using the rebuilt layout instead")
        return None, None
    rows = cvdoc.summary(U)
    return (U, rows) if len(rows) >= 3 else (None, None)


def cv_for_claude(pdir):
    """(the CV's pieces or None, the CV as data, the CV as text for Claude)."""
    cv = load(pdir / "data" / "cv_base.json")
    U, rows = cv_pieces(pdir)
    if not U:
        return None, cv, "CV (structured):\n" + json.dumps({k: cv[k] for k in ("name", "sections")}, ensure_ascii=False)
    text = "CV pieces (id, list, heading, lines, text), one JSON per line:\n" + "\n".join(
        json.dumps([x["id"], x["list"], x["under"], x["lines"], x["text"]], ensure_ascii=False) for x in rows
    )
    lists = {lid: [i["id"] for i in L["items"]] for lid, L in U["lists"].items() if len(L["items"]) > 1}
    return U, cv, text + "\nLists (in their current order): " + json.dumps(lists)


def safe_tailoring(U, cv, p):
    """What Claude suggested for one job, keeping only changes that leave the CV's facts and format alone. (tailoring, notes)"""
    if not U:
        return tailoring(cv, p)
    import cvdoc

    edits, orders, notes = cvdoc.check(U, p.get("edits", []), p.get("orders", []), " ".join(it["text"] for it in U["all"]), max_edits=4)
    tail = {"pdf_edits": edits, "pdf_orders": orders} if edits or orders else {}
    if tail:
        was = {it["id"]: it["text"] for it in U["items"]}
        tail["pdf_before"] = {i: was[i] for i in edits}
    if edits:
        tail["pdf_why"] = {e["id"]: (e.get("why") or "").strip()[:160] for e in p.get("edits", []) if e.get("id") in edits}
    return tail, notes


def pick(pdir):
    from .llm import PICK_MODEL, ask_json

    prof = load(pdir / "data" / "profile.json")
    short = load(pdir / "data" / "shortlist.json", {})
    growth, salary = load(SHARED / "growth.json", {}), load(SHARED / "salary.json", {})
    per = prof.get("picks_per_bucket", 5)
    U, cv, cvtxt = cv_for_claude(pdir)
    jobs = {}
    lines = []
    for b, rs in short.items():
        for r in rs:
            jobs[r["id"]] = (b, r)
            g = growth.get(r["company"]) or {}
            lines.append(
                json.dumps(
                    {
                        "id": r["id"],
                        "area": b,
                        "title": r["title"],
                        "company": r["company"],
                        "location": r["location"],
                        "stage": r["ctype"],
                        "score": r["score"],
                        "headcount": g.get("employees"),
                        "growth_12m_pct": g.get("growth_12m_pct"),
                        "match_matrix": r.get("match"),
                        "salary_eur_k": r.get("salary_eur_k"),
                        "must_haves": r.get("must_haves"),
                        "posting": r["desc"],
                    },
                    ensure_ascii=False,
                )
            )
    areas = ", ".join(f'"{b["id"]}" ({b["label"]})' for b in prof["buckets"])
    msg = (
        f"Areas: {areas}. Pick {PICKS} in all, about {per} per area.\n{work_text(prof)}\n{preferences_text(prof)}\nSalary benchmarks (EUR thousands/year): {json.dumps(salary)}\n\n"
        f"{cvtxt}\n\nShortlist, one JSON per line:\n" + "\n".join(lines)
    )
    schema = PICK_SCHEMA if U else OLD_PICK_SCHEMA
    out = ask_json(pick_system(per, bool(U)), msg, schema, effort="high", max_tokens=64000, label="pick 15", model=PICK_MODEL)
    top, used = [], set()
    for p in out["picks"]:
        if p["id"] not in jobs:
            print(f"  dropped a pick with unknown id {p['id']}")
            continue
        b, r = jobs[p["id"]]
        if r["company"].lower() in used:
            continue
        used.add(r["company"].lower())
        tail, notes = safe_tailoring(U, cv, p)
        for n in notes:
            print(f"  {r['company']}: {n}")
        top.append(
            {
                "id": p["id"],
                "bucket": b,
                "rank": p["rank"],
                "company": r["company"],
                "title": r["title"],
                "reasons": p["reasons"][:3],
                "growth_note": p["growth_note"],
                "salary_note": p["salary_note"],
                "tailor": bool(tail),
                "tailoring": tail,
                "check_notes": notes if U else [],
            }
        )
    top.sort(key=lambda t: ([x["id"] for x in prof["buckets"]].index(t["bucket"]) if t["bucket"] in [x["id"] for x in prof["buckets"]] else 9, t["rank"]))
    top = spread(top, PICKS)
    save(pdir / "data" / "top15.json", top)
    print(f"  {len(top)} picks")


def spread(top, most):
    """At most `most` picks, dropping the lowest ranks first, in the same order and ranked 1, 2, 3... in each area."""
    keep = {t["id"] for t in sorted(top, key=lambda t: t["rank"])[:most]}
    out, n = [t for t in top if t["id"] in keep], collections.Counter()
    for t in out:
        n[t["bucket"]] += 1
        t["rank"] = n[t["bucket"]]
    return out


WHY_SCHEMA = obj({"reasons": arr(obj({"id": S, "why": S}))})


def explain_changes(pdir, t, post=""):
    """Write the missing reasons for a pick's CV changes (picks made before reasons were kept). Small model, about $0.001."""
    from .llm import SMALL_MODEL, ask_json

    tail = t.get("tailoring") or {}
    why, was = tail.get("pdf_why") or {}, tail.get("pdf_before") or {}
    todo = [{"id": i, "before": was.get(i, ""), "after": x} for i, x in (tail.get("pdf_edits") or {}).items() if not why.get(i)]
    if not todo:
        return
    out = ask_json(
        "A CV line was reworded for one job. For each change, say in one plain sentence of at most 20 words what in the "
        "job it brings the line closer to. Use only the texts given. Don't praise the change.",
        f"Job: {t['title']} at {t['company']}\nWhat fits: {json.dumps(t.get('reasons', []), ensure_ascii=False)}\n"
        f"Post: {post[:3000]}\n\nChanges: {json.dumps(todo, ensure_ascii=False)}",
        WHY_SCHEMA,
        effort="low",
        max_tokens=4000,
        label="reasons for CV changes",
        model=SMALL_MODEL,
    )
    new = {r["id"]: r["why"].strip()[:160] for r in out["reasons"] if r["id"] in {x["id"] for x in todo}}
    t["tailoring"] = {**tail, "pdf_why": {**why, **new}}


def _sentences(t):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", t.strip()) if s.strip()]


def tailoring(cv, p):
    """Keep only changes that leave the CV's format and facts alone. Returns (tailoring, notes)."""
    t, notes = {}, []
    secs = cv["sections"]
    objective = next((s for s in secs if s["type"] == "text"), None)
    if objective and p["objective"]:
        a, b = _sentences(objective["text"]), _sentences(p["objective"])
        changed = sum(1 for op in difflib.SequenceMatcher(a=a, b=b).get_opcodes() if op[0] != "equal")
        if len(a) == len(b) and changed <= 1:
            t["objective"] = p["objective"]
        else:
            notes.append("objective rewrite changed more than one sentence; kept the original")
    entries = {e["id"]: e for s in secs if s["type"] == "entries" for e in s["entries"]}
    order = {}
    for bo in p["bullet_order"]:
        e = entries.get(bo["entry_id"])
        if e and sorted(bo["order"]) == list(range(len(e["bullets"]))):
            order[bo["entry_id"]] = [e["bullets"][i] for i in bo["order"]]
    if order:
        t["bullets"] = order
    leads = [it["id"] for s in secs if s["type"] == "leads" for it in s["items"]]
    if leads and sorted(set(p["further_order"]) & set(leads)) == sorted(leads):
        t["further_order"] = [i for i in p["further_order"] if i in leads]
    skills = next((it["text"] for s in secs if s["type"] == "labels" for it in s["items"] if it["id"] == "skills"), None)
    if skills and p["skills"]:
        sep = " | " if " | " in skills else ", " if ", " in skills else " · "
        own = [x.strip() for x in skills.split(sep.strip()) if x.strip()]
        blob = json.dumps(cv, ensure_ascii=False).lower()
        keep = [x for x in p["skills"] if x in own or re.search(r"\b" + re.escape(x.lower()) + r"\b", blob)]
        dropped = [x for x in p["skills"] if x not in keep]
        if dropped:
            notes.append(f"dropped skills not found in the CV: {', '.join(dropped)}")
        keep += [x for x in own if x not in keep]
        t["skills"] = sep.join(dict.fromkeys(keep))
    return t, notes


# ---------------------------------------------------------------- contacts (optional)
CONTACT_SCHEMA = obj(
    {
        "companies": arr(
            obj(
                {
                    "company": S,
                    "contacts": arr(
                        obj(
                            {
                                "name": S,
                                "title": S,
                                "linkedin": S,
                                "owns_hire": {"type": "string", "enum": ["high", "medium", "low"]},
                                "owns_hire_why": S,
                                "recent_kind": {"type": "string", "enum": ["own post", "company news", "none found"]},
                                "recent_date": S,
                                "recent_text": S,
                                "recent_url": S,
                                "draft_subject": S,
                                "draft_body": S,
                            }
                        )
                    ),
                }
            )
        )
    }
)


def contacts(pdir, companies=6, top=None):
    prof, cv = load(pdir / "data" / "profile.json"), load(pdir / "data" / "cv_base.json")
    top = top or load(pdir / "data" / "top15.json", [])
    best = sorted(top, key=lambda t: t["rank"])[:companies]
    system = f"""You find who to write to about a job, using public web pages only, and draft a short first email.
{NO_FACTS} For each company: up to 2 people - the likely hiring manager for the role and their manager - with a public
source (company site, LinkedIn public page, press). Never guess an email address. owns_hire: how likely they decide
this hire. recent_*: one recent public post or company news item worth mentioning, with its URL, or "none found".
Draft: 90-140 words, in the language the company works in, in the first person as {prof["first_name"]}, linking one
real CV fact to the role and the recent item; plain, no flattery, ends asking for a 15-minute chat. Do not send anything."""
    roles = "\n".join(f"- {t['company']}: {t['title']} (job id {t['id']})" for t in best)
    out = _contacts_with_web(system, cv, roles)
    by = {t["company"]: t for t in best}
    res = []
    for c in out["companies"]:
        t = by.get(c["company"])
        if not t:
            continue
        res.append(
            {
                "company": t["company"],
                "job_title": t["title"],
                "bucket": t["bucket"],
                "rank": t["rank"],
                "contacts": [
                    {
                        "name": p["name"],
                        "title": p["title"],
                        "email": "",
                        "email_verified": False,
                        "linkedin": p["linkedin"],
                        "owns_hire": p["owns_hire"],
                        "owns_hire_why": p["owns_hire_why"],
                        "recent": {"date": p["recent_date"], "kind": p["recent_kind"], "text": p["recent_text"], "url": p["recent_url"]},
                        "do_not_contact": False,
                        "draft_lang": "",
                        "draft_subject": p["draft_subject"],
                        "draft_body": p["draft_body"],
                    }
                    for p in c["contacts"]
                ],
            }
        )
    save(pdir / "data" / "outreach.json", res)
    print(f"  {sum(len(r['contacts']) for r in res)} people at {len(res)} companies (no emails; find them yourself)")


def _contacts_with_web(system, cv, roles):
    """Same request, with Anthropic's web search and fetch tools so the model can read public pages."""
    from .llm import MODEL, LLMError, client, record

    with client().beta.messages.stream(
        model=MODEL,
        max_tokens=64000,
        system=system,
        messages=[{"role": "user", "content": f"CV:\n{json.dumps(cv['sections'], ensure_ascii=False)}\n\nRoles:\n{roles}"}],
        tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 20}, {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 10}],
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": CONTACT_SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    ) as stream:
        msg = stream.get_final_message()
    record(msg, "find contacts")
    if msg.stop_reason == "refusal":
        raise LLMError("Claude declined the contacts step.")
    text = [b.text for b in msg.content if b.type == "text"]
    try:
        return json.loads(text[-1])
    except (IndexError, json.JSONDecodeError) as e:
        raise LLMError(f"The contacts answer was not valid JSON ({e}); run `radar contacts` again.") from e
