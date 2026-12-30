"""Score raw LinkedIn postings against one person's profile (people/<slug>/data/profile.json).

  python build.py --person <slug> --candidates   -> data/to_classify.json   companies behind the best jobs not yet in companies.json
  python build.py --person <slug> --shortlist    -> data/shortlist.json     top 10 per bucket (one list per bucket in profile.json) for research
  python build.py --person <slug>                -> site/jobs.json          the best jobs, at least 50 when there are that many, with top15
  python build.py --person <slug> --more         -> the same page with data/shown.json's number of jobs, keeping the search's date
  python build.py --person <slug> --own          -> the same page with the jobs the person added (data/own.json) scored again

Agent-maintained inputs (all optional):
  data/companies.json  {name: {type, note, domain?}}
  data/growth.json     {name: {employees, growth_12m_pct, as_of, source}}   headcount research via treg
  data/salary.json     {"ES": {p25, p50, p75, currency:"EUR"}, ...}         salary benchmarks via treg
  data/top15.json      [{id, bucket, reasons:[...], growth_note, salary_note, cv:"cv/<file>.html", pdf:"<file>.pdf"}]
  data/picks.json      [{id, why}]  (legacy highlight strip; may be empty)
"""

import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import places  # noqa: E402
import requirements  # noqa: E402
import roles  # noqa: E402
import switches  # noqa: E402
from common import DATA, SHARED, SITE, profile  # noqa: E402
from common import load as _load  # noqa: E402
from common import save as _save  # noqa: E402
from match import CRITERIA, FX, STAGE_TABLE, SYMBOL, clamp, combine, prefs, role_score, role_stems, weights  # noqa: E402

P = profile()
SHOW = 100  # jobs on the page at first; "find more" adds to it
PER_COMPANY, CLASSIFY_POOL = 3, 300
SHORTLIST = 27  # read closely to choose the 15
LOC = {l["label"]: l for l in P["locations"]}
WANTED = places.wanted(P)
PREF = prefs(P)
WEIGHTS = weights(PREF)
STEMS = role_stems(PREF["roles"])
ROLE_STEMS = [(r, x[0]) for r in PREF["roles"] if (x := role_stems([r]))]
FACTS = requirements.cv_facts(_load(DATA / "cv_base.json", {}), P)
SHARED_FILES = {"companies.json", "growth.json", "salary.json"}


def load(name, default):
    return _load((SHARED if name in SHARED_FILES else DATA) / name, default)


CATEGORY_RULES = [
    (
        "Hybrid",
        r"founder'?s? associate|chief of staff|bizops|business operations|strategy (&|and) op|strategy & ops|"
        r"go[- ]to[- ]market|\bgtm\b|revenue operations|revops|product operations|growth|solutions engineer|"
        r"sales engineer|technical account|implementation|customer success engineer|ai operations|"
        r"business analyst|venture|special projects|program|consult|transformation|automation",
    ),
    ("Product", r"product manager|product owner|\bapm\b|product analyst|product (strategy|specialist|associate)|product ops"),
    ("Developer", r"engineer|developer|software|full[- ]?stack|front[- ]?end|back[- ]?end|devops|\bsde\b|programmer|data scientist|machine learning|\bml\b"),
    ("Operations", r"operations|\bops\b|operat|analyst|associate|coordinator|planner|specialist"),
]
SENIOR_TITLE = (
    r"\b(senior|sénior|sr\.?|lead|head|principal|staff|director|directora|directeur|directrice|diretor|diretora|"
    r"direttore|vp|vice president|chief(?! of staff)|manager ii|manager iii|expert|experto|experta|jefe|jefa|"
    r"leiter|leiterin|gerente|consultant senior|responsable de departamento|abteilungsleiter)\b"
)
TOP_TITLE = r"\b(senior|sénior|sr\.?|principal|staff engineer|director|directora|directeur|directrice|head of|vp|vice president)\b"
JUNIOR_TITLE = (
    r"\b(junior|júnior|jr\.?|associate|analyst|analista|graduate|graduado|graduada|entry|trainee|early career|"
    r"new grad|apm|assistant|asistente|assistente|auxiliar|ayudante|débutant|débutante|einsteiger|berufseinsteiger|"
    r"recién titulado|recien titulado|neolaureato)\b"
)
INTERN = (
    r"\b(intern|internship|prácticas|practicas|becario|becaria|beca|pasantía|pasantia|pasante|stage|stagiaire|"
    r"alternance|alternant|apprenti|werkstudent|working student|praktikum|praktikant|praktikantin|estágio|estagio|"
    r"estagiário|estagiaria|tirocinio|tirocinante|stagista|stagiair|apprentice|apprenticeship)\b"
)
SHORT_CONTRACT = r"\b(temporary|temp|fixed[- ]term|interim|seasonal|contractor|freelance|temporal|sustitucion|cdd|befristet\w*|saison\w*|tijdelijk)\b"
STARTUP_TEXT = (
    r"start-?up|scale-?up|series [a-d]\b|seed (round|stage|funded)|pre-seed|venture[- ]backed|vc[- ]backed|"
    r"y ?combinator|backed by|fast[- ]growing|hyper-?growth|founded in 20[12]\d|early[- ]stage|founding team|"
    r"raised \$|raised €|million in funding"
)
CORP_TEXT = r"fortune 500|multinational|global leader|more than \d{2},?\d{3} (employees|people)|over \d{2},?\d{3} employees|listed on"
PUBLIC_TEXT = (
    r"\b(public sector|government|ministry|ministerio|ministère|ministerium|council|ayuntamiento|municipality|"
    r"municipal|hospital|nhs|health service|servicio de salud|clinic|clínica|university|universidad|université|"
    r"universität|school|colegio|escuela|école|schule|non-?profit|ngo|ong|charity|foundation|fundación|"
    r"fondation|stiftung|united nations|public administration|administración pública)\b"
)
AGENCY_NAME = (
    r"recruit|staffing|talent|hays|randstad|adecco|michael page|page group|robert half|manpower|jobgether|hiring|headhunt|search partners|crossover|outsourc"
)
AGENCY_INDUSTRY = r"staffing and recruiting|human resources services"

PROFILE_PLUS = [tuple(x) for x in P.get("skills_plus", [])]
HEAVY_DEV = r"\b(java|kotlin|golang|\bgo\b|c\+\+|c#|\.net|rust|kubernetes|terraform|react native|ios|android|embedded)\b"
LANG_NAMES = {
    "en": "english|inglés|ingles|anglais|englisch|inglese|inglês",
    "es": "spanish|español|espanol|castellano|espagnol|spanisch",
    "fr": "french|français|francais|francés|frances|französisch",
    "de": "german|deutsch|alemán|aleman|allemand",
    "nl": "dutch|nederlands|neerlandés|néerlandais",
    "pt": "portuguese|português|portugues|portugués|portugais",
    "it": "italian|italiano|italien",
    "pl": "polish|polski|polaco",
    "sv": "swedish|svenska|sueco",
    "da": "danish|dansk",
    "no": "norwegian|norsk",
    "fi": "finnish|suomi",
    "cs": "czech|čeština",
    "ro": "romanian|română",
    "hu": "hungarian|magyar",
    "el": "greek|ελληνικά",
    "tr": "turkish|türkçe",
    "ru": "russian|русский",
    "uk": "ukrainian",
    "ar": "arabic|árabe|arabe",
    "he": "hebrew",
    "hi": "hindi",
    "zh": "chinese|mandarin|cantonese|中文",
    "ja": "japanese|日本語",
    "ko": "korean|한국어",
    "ca": "catalan|català|catalán",
    "eu": "basque|euskera",
    "gl": "galician|galego",
}
NEED = (
    r"(fluent|native|excellent|proficient|business[- ]level|full professional|verhandlungssicher|fließend|courant|"
    r"nativo|nativa|fluido|fluida|dominio|imprescindible|obligatorio|required|mandatory|exigé|obrigatório)"
)
AFTER = (
    r"(fluent|fluency|native|c1|c2|required|mandatory|essential|obligatorio|imprescindible|zwingend|exigé|obrigatório|"
    r"fluido|fluida|courant|fließend|nativo|nativa|verhandlungssicher)"
)
NAMED = re.compile(r"\b(?:%s)\b" % "|".join(n for c, n in LANG_NAMES.items() if c not in P.get("languages", [])))
LANG_GATE = [
    (r"%s[^.]{0,40}\b(%s)\b|\b(%s)\b[^.]{0,25}%s" % (NEED, names, names, AFTER), "needs " + names.split("|")[0].title(), set(names.split("|")))
    for code, names in LANG_NAMES.items()
    if code not in P.get("languages", [])
]
GERMAN_WORDS = r"\b(und|wir|sie|für|mit|deine|unser|erfahrung|kenntnisse)\b"
DUTCH_WORDS = r"\b(jij|wij|voor|ervaring|kennis|onze|bent|werkzaamheden)\b"
CUR_RX = r"(€|£|us\$|c\$|a\$|r\$|mx\$|s\$|\$|₹|¥|zł|kr|chf|fr\.|" + "|".join(c.lower() for c in FX) + r")"


# ads only open to people who are enrolled somewhere, and ads that want someone at once
ENROLLED = (
    r"currently enrolled|(?:be|are|still) enrolled|enrolled (?:in|at) (?:a|an|your)|convenio (?:de prácticas|de cooperación|de colaboración|con (?:tu |la |una )?(?:universidad|escuela))|"
    r"(?:firmar|realizar|posibilidad de) (?:un )?convenio|convention de stage|immatrikuliert|eingeschrieben"
)
AT_ONCE = (
    r"immediate (?:start|joiner|availability|hire)|(?:start|available|join) immediately|(?:start|starting)[^.]{0,12}\basap\b|incorporación inmediata|"
    r"disponibilidad inmediata|ab sofort|disponibilité immédiate|dès que possible|disponibilità immediata"
)
FAR_SCORE = 64  # the most a role can score when it asks for clearly more experience than the CV shows


def salary_eur(job):
    """Annual salary range in EUR thousands from the salary field or the description, else None (any currency in FX)."""
    text = " ".join(str(x) for x in (job.get("salary"), (job.get("description") or "")[:4000]) if x and x != "None")
    num = r"(\d{1,3}(?:[.,\s'’]\d{2,3})*[.,\s'’]\d{3}|\d{2,4})(?:\s?(k|mil|000))?"
    rx = re.compile(CUR_RX + r"?\s?" + num + r"\s?" + CUR_RX + r"?\s?(?:-|–|to|a|bis|à|até)\s?" + CUR_RX + r"?\s?" + num + r"\s?" + CUR_RX + "?", re.I)
    for m in rx.finditer(text):
        cur = next((g for g in (m.group(1), m.group(4), m.group(5), m.group(8)) if g), "").lower()
        if not cur:
            continue
        code = SYMBOL.get(cur) or cur.upper()
        if code not in FX:
            continue

        def amount(digits, k):
            v = int(re.sub(r"\D", "", digits))
            return v * 1000 if (k and k.lower() in ("k", "mil", "000")) else v

        lo, hi = amount(m.group(2), m.group(3)), amount(m.group(6), m.group(7))
        lo_k, hi_k = lo * FX[code] / 1000, hi * FX[code] / 1000
        monthly = 0.3 <= lo_k <= 15 and lo_k <= hi_k <= 20 and re.search(r"month|mes|mois|monat|mês|/m\b", text[m.end() : m.end() + 25], re.I)
        after = text[m.end() : m.end() + 25]
        hourly = hi_k <= 0.25 and re.search(r"hour|/h\b|/hr\b|\bhr\b|hora|heure|stunde", after, re.I)
        if monthly:
            lo_k, hi_k = lo_k * 12, hi_k * 12
        elif hourly:
            lo_k, hi_k = lo_k * 2000, hi_k * 2000  # about 2,000 paid hours a year
        floor = 2 if FX[code] < 0.05 else 8  # yearly pay can be low in euros where the currency is weak
        if floor <= lo_k <= 400 and lo_k <= hi_k <= 500:
            return round(lo_k), round(hi_k)
    return None


FAMILIES = [(f[0], f[1], f[2] if len(f) > 2 else 0) for f in P.get("role_families", []) if f and len(f) >= 2]


def family_of(title):
    """(name, strength) of the person's role a title belongs to; "Other" = none of them. The rule that fits best wins.
    Profiles from before role families existed fall back to the original tech/business families."""
    t = title.lower()
    if roles.unasked(title, FAMILIES):
        return "Other", 0
    hits = [(f[0], f[2]) for f in FAMILIES if roles.belongs(title, f) or f[2] != roles.FROM_CV and re.search(f[1], t)]
    if hits:
        return max(hits, key=lambda h: h[1])
    if not FAMILIES:
        return next(((name, 0) for name, rx in CATEGORY_RULES if re.search(rx, t)), ("Other", 0))
    words = {w[:5] for w in re.findall(r"[^\W\d_]+", t)}
    return next(((name, 0) for name, stems in ROLE_STEMS if stems <= words), ("Other", 0))


def categorize(title):
    return family_of(title)[0]


def company_guess(job):
    low = (job.get("company") or "").lower()
    ind, desc = (job.get("industries") or "").lower(), (job.get("description") or "").lower()
    if re.search(AGENCY_NAME, low) or re.search(AGENCY_INDUSTRY, ind):
        return "agency"
    if re.search(PUBLIC_TEXT, low) or re.search(
        r"government administration|hospitals and health care|"
        r"higher education|primary and secondary education|non-?profit",
        ind,
    ):
        return "public"
    if re.search(CORP_TEXT, desc):
        return "corporate"
    if re.search(STARTUP_TEXT, desc):
        return "startup"
    return "other"


def bucket_of(job, remote, hybrid):
    ids = [b["id"] for b in P["buckets"]]
    b = job.get("bucket") or LOC.get(job["region"], {}).get("bucket", "europe")
    if b != "remote" and b != ids[0] and (remote or hybrid) and "remote" in ids:
        return "remote"
    return b if b in ids else ids[-1] if ids[-1] != "remote" else ids[0]


def score(job, companies, growth):
    """Score one job on the match matrix (see match.py). Returns the weighted total and the parts."""
    title, desc = job.get("title") or "", job.get("description") or ""
    tl, dl = title.lower(), desc.lower()
    why = []
    cat, strength = family_of(title)
    if cat == "Hybrid" and not FAMILIES:
        why.append("tech × business")
    # cv: skills, seniority, years, languages
    cv = 45
    if re.search(INTERN, tl):
        if PREF["level"] == "internship":
            cv += 10
            why.append("internship")
        else:
            cv -= 35
            why.append("internship")
    senior = PREF["level"] in ("senior", "lead")
    if re.search(SENIOR_TITLE, tl) or (PREF["level"] == "lead" and re.search(r"\bmanager\b", tl)):
        cv += 10 if senior else -20 if PREF["level"] == "experienced" else -35
        why.append("senior title")
    elif re.search(JUNIOR_TITLE, tl):
        cv += -15 if senior else 4 if PREF["level"] == "experienced" else 10
        why.append("junior-friendly title")
    sen = (job.get("seniority") or "").lower()
    cv += {"entry level": 6, "associate": 6, "director": -30, "executive": -30, "mid-senior level": -6}.get(sen, 0) if not senior else 0
    needs = requirements.compare(job, FACTS) if cat != "Other" else None  # skipped where it can't matter
    yrs, have = requirements.years_asked(job, needs), FACTS["years"]
    far = requirements.out_of_reach(yrs, have)
    if yrs is not None:
        cv += -25 if far else 8
        why.append(f"asks {yrs}+ yrs, your CV shows {have or 'none'}" if far else f"asks {yrs}+ yr{'s' if yrs > 1 else ''}")
    if PREF["work"] == "studying" and re.search(INTERN, tl) and PREF["level"] != "internship":
        cv += 25  # still open to someone who studies
    elif PREF["work"] in ("working", "between") and re.search(ENROLLED, dl):
        cv -= 30
        why.insert(0, "for enrolled students")
    if PREF["start"] in ("now", "3+") and re.search(AT_ONCE, dl):
        cv += 5 if PREF["start"] == "now" else -15
        why.append("wants someone now")
    if not FAMILIES and cat == "Developer" and P.get("developer_light_only") and re.search(HEAVY_DEV, dl):
        cv -= 12
    fit = 0
    for rx, pts, label in PROFILE_PLUS:
        if re.search(rx, dl) or re.search(rx, tl):
            fit += pts
            if pts >= 4 and len(why) < 6:
                why.append(label)
    cv += min(fit, 20) * 2
    gated = False
    named = set(NAMED.findall(dl))  # only the languages an ad mentions need the slower check
    for rx, label, names in LANG_GATE:
        if names & named and re.search(rx, dl):
            cv -= 45
            gated = True
            why.insert(0, label)
            break
    else:
        sample = dl[:1500]
        if "de" not in P.get("languages", []) and len(re.findall(GERMAN_WORDS, sample)) > 12:
            cv -= 35
            gated = True
            why.insert(0, "posting in German")
        elif "nl" not in P.get("languages", []) and len(re.findall(DUTCH_WORDS, sample)) > 10:
            cv -= 35
            gated = True
            why.insert(0, "posting in Dutch")
    # what the ad says it needs, against what the CV shows
    cv = clamp(cv)
    pts = requirements.rank_points(needs, FACTS) if needs and not gated else None
    if needs and pts is not None:
        cv += pts
        why.append(f"CV shows {needs['met']} of {needs['total']} must-haves")
    # role
    role = role_score(title, desc, cat, STEMS, strength)
    name = job.get("company") or ""
    avoid_hit = next((w for w in PREF["avoid"] if w in (tl + " " + name.lower() + " " + (job.get("industries") or "").lower())), None)
    if avoid_hit:
        role = 0
        why.insert(0, f"you said avoid: {avoid_hit}")
    # place
    blob = (job.get("location") or "") + " " + dl[:2500]
    remote = bool(re.search(r"\bremote\b|remoto|teletrabajo|work from home|fully distributed", blob))
    hybrid = bool(re.search(r"\bhybrid\b|híbrido|hibrido", blob))
    loc = LOC.get(job["region"], {})
    if remote and PREF["remote"]:
        place = 90
    elif job.get("wider"):
        place = 35
        why.append("outside the places you chose")
    elif loc.get("bucket") == P["buckets"][0]["id"]:
        place = min(100, 70 + 3 * loc.get("boost", 0))
    elif loc.get("bucket") == "remote":
        place = 55
    else:
        place = 65 + (10 if hybrid else 0)
    if "balance" in PREF["goals"] and (remote or hybrid):
        place = min(100, place + 10)
    if "long_term" in PREF["goals"] and re.search(SHORT_CONTRACT, tl + " " + str(job.get("employment_type") or "").lower()):
        cv = clamp(cv - 20)
        why.insert(0, "short contract")
    # stage
    known = companies.get(name) or {}
    ctype = known.get("type") or company_guess(job)
    stage = STAGE_TABLE[PREF["stage"]].get(ctype, 50)
    startup_recruiter = ctype == "agency" and re.search(r"startup|scale-up|venture", known.get("note", ""), re.I)
    if startup_recruiter:
        stage = 70
        why.insert(0, "recruiter for a startup")
    if ctype in ("startup", "scaleup"):
        why.insert(0, ctype)
    # growth
    g = (growth.get(name) or {}).get("growth_12m_pct")
    if isinstance(g, (int, float)):
        gr = 100 if g >= 20 else 80 if g >= 5 else 60 if g >= 0 else 35 if g > -5 else 15
        if abs(g) >= 5:
            why.insert(0, f"headcount {g:+.0f}% in 12 mo")
    else:
        gr = 50
    # pay
    sal = salary_eur(job)
    if sal:
        floor = PREF["min_k"] or 30
        pay = 100 if sal[1] >= floor + 10 else 85 if sal[1] >= floor else clamp(85 - (floor - sal[1]) * 4)
    else:
        pay = 50
    m = {"cv": clamp(cv), "role": role, "place": place, "stage": stage, "pay": pay, "growth": gr}
    s = combine(m, WEIGHTS)
    if gated:
        s -= 12
    if ctype == "agency" and not startup_recruiter:
        s -= 15
    if cat == "Other" or avoid_hit:
        s -= 15
    try:
        if (date.today() - date.fromisoformat(job.get("posted_on") or "")).days <= 2:
            s += 2
            why.append("fresh")
    except ValueError:
        pass
    if far:
        s = min(s, FAR_SCORE)
    return clamp(s), cat, ctype, why, remote, hybrid, yrs, sal, m


def good(r):
    """Worth showing: one of the person's roles, a fair score, and not a recruiter."""
    return r["cat"] != "Other" and r["sc"] >= 40 and r["ctype"] != "agency"


def in_reach(r):
    """Can be one of the best picks: the ad doesn't ask for clearly more experience than the CV shows. The rest stay in the list."""
    return not requirements.out_of_reach(r["yrs"], FACTS["years"]) and not (
        PREF["level"] in ("internship", "entry") and re.search(TOP_TITLE, (r["j"].get("title") or "").lower())
    )


def shown_of(rows, must, limit, more=False):
    """The jobs for the page, best first: a few per company, and more from the same companies only if there is room.
    When the person asked for more, a company's number of roles no longer keeps any out."""
    keep, per_co, inside = [], {}, set()
    for most in (PER_COMPANY, PER_COMPANY * 3, *([len(rows)] if more else [])):
        for i, r in enumerate(rows):
            co, picked = (r["j"].get("company") or "").strip().lower(), str(r["j"].get("job_id") or r["j"].get("url")) in must
            if i in inside or not picked and (not good(r) or len(keep) >= limit or per_co.get(co, 0) >= most):
                continue
            per_co[co] = per_co.get(co, 0) + 1
            inside.add(i)
            keep.append(r)
    return sorted(keep, key=lambda r: -r["sc"]), per_co


def must_haves(j):
    r = requirements.compare(j, FACTS)
    must = [i for i in r["items"] if i["must"]]
    if not must or not FACTS["readable"]:
        return None
    return {
        "on_cv": [i["label"] for i in must if i["status"] == "met"],
        "close": [i["label"] for i in must if i["status"] == "close"],
        "not_on_cv": [i["label"] for i in must if i["status"] == "missing"],
    }


def row(j, companies, growth):
    sc, cat, ctype, why, remote, hybrid, yrs, sal, m = score(j, companies, growth)
    return dict(sc=sc, m=m, cat=cat, ctype=ctype, why=why, remote=remote, hybrid=hybrid, yrs=yrs, sal=sal, j=j, bucket=bucket_of(j, remote, hybrid))


def in_places(j):
    """Whether the job is in one of the places they chose. A search saved by an older version may hold others."""
    loc = j.get("location") or ""
    if not loc:
        return j.get("region") in LOC
    remote = LOC.get(j.get("region"), {}).get("bucket") == "remote" or j.get("bucket") == "remote"
    remote = remote or bool(re.search(r"\bremot", f"{loc} {j.get('title') or ''}".lower()))
    return any(places.fits(w, loc, j.get("country"), remote) for w in WANTED)


def scored_jobs():
    raw = load("raw.json", None)
    companies, growth = load("companies.json", {}), load("growth.json", {})
    rows, dupes = [], set()
    if not switches.linkedin():  # an earlier search may still hold LinkedIn jobs: they are left out, not deleted
        raw["jobs"] = [j for j in raw["jobs"] if j.get("source", "linkedin") != "linkedin"]
    raw["jobs"] = [{**j, "location": places.tidy(WANTED, j.get("location"))} for j in raw["jobs"] if in_places(j)]
    for j in raw["jobs"]:
        key = ((j.get("title") or "").lower().strip(), (j.get("company") or "").lower().strip())
        if key in dupes:
            continue
        dupes.add(key)
        rows.append(row(j, companies, growth))
    rows.sort(key=lambda r: -r["sc"])
    return raw, companies, rows


def entry(r, companies):
    """One job as the results page shows it."""
    j, sal = r["j"], r["j"].get("salary")
    return {
        "id": str(j.get("job_id") or j.get("url")),
        "title": j.get("title"),
        "company": j.get("company"),
        "location": j.get("location"),
        "region": j.get("region"),
        "bucket": r["bucket"],
        "url": j.get("url"),
        "posted": j.get("posted_on"),
        "source": j.get("source", "linkedin"),
        "ats": j.get("ats"),
        "category": r["cat"],
        "ctype": r["ctype"],
        "note": (companies.get(j.get("company") or "") or {}).get("note", ""),
        "score": r["sc"],
        "match": r["m"],
        "why": r["why"][:6],
        "remote": r["remote"],
        "hybrid": r["hybrid"],
        "years": r["yrs"],
        "seniority": j.get("seniority"),
        "industry": j.get("industries"),
        "salary": None if sal in (None, "None", "") else sal,
        "salary_eur_k": r["sal"],
        "desc": re.sub(r"\s+", " ", j.get("description") or "")[:900],
    }


def own_jobs():
    """The jobs the person added themselves (radar/own_jobs.py), scored like the others. All are shown, however low the score."""
    own, companies, growth = load("own.json", []), load("companies.json", {}), load("growth.json", {})
    out = [{**entry(row(o["job"], companies, growth), companies), "pick": o["pick"]} for o in own]
    requirements.attach(out, [o["job"] for o in own], FACTS)
    return out


def load_site():
    return _load(SITE / "jobs.json", {})


def main():
    if "--own" in sys.argv:
        site = load_site()
        site["own"] = own_jobs()
        _save(SITE / "jobs.json", site, compact=True)
        print(f"{len(site['own'])} jobs you added")
        return
    raw, companies, rows = scored_jobs()
    if "--candidates" in sys.argv:
        todo = {}
        for r in rows[:CLASSIFY_POOL]:
            j, name = r["j"], (r["j"].get("company") or "").strip()
            if name and name not in companies and name not in todo:
                todo[name] = {
                    "guess": r["ctype"],
                    "industry": j.get("industries"),
                    "title": j.get("title"),
                    "snippet": re.sub(r"\s+", " ", j.get("description") or "")[:260],
                }
        (DATA / "to_classify.json").write_text(json.dumps(todo, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(todo)} companies to classify -> data/to_classify.json")
        return
    if "--shortlist" in sys.argv:
        short = {b["id"]: [] for b in P["buckets"]}
        used, each = set(), -(-SHORTLIST // len(short))
        # an even share for each area first, then the best of the rest wherever they are, so a quiet area doesn't mean fewer picks
        for r, full in [(r, each) for r in rows] + [(r, SHORTLIST) for r in rows]:
            b = short[r["bucket"]]
            co = (r["j"].get("company") or "").lower()
            if sum(map(len, short.values())) >= SHORTLIST:
                break
            if good(r) and in_reach(r) and r["sc"] >= 45 and len(b) < full and co not in used:
                used.add(co)
                j = r["j"]
                b.append(
                    {
                        "id": str(j.get("job_id")),
                        "score": r["sc"],
                        "title": j.get("title"),
                        "company": j.get("company"),
                        "location": j.get("location"),
                        "region": j.get("region"),
                        "ctype": r["ctype"],
                        "domain": (companies.get(j.get("company") or "") or {}).get("domain"),
                        "salary_eur_k": r["sal"],
                        "why": r["why"],
                        "match": r["m"],
                        "must_haves": must_haves(j),
                        "desc": requirements.digest(j),
                        "url": j.get("url"),
                    }
                )
        (DATA / "shortlist.json").write_text(json.dumps(short, ensure_ascii=False, indent=1), encoding="utf-8")
        for k, v in short.items():
            print(f"[{k}]")
            for x in v:
                print(f"  {x['score']:>3} {x['id']} {x['title'][:50]:<50} | {x['company'][:26]:<26} | {x['ctype']} | {x['salary_eur_k']}")
        return

    seen, today = load("seen.json", {}), date.today().isoformat()
    here = {str(r["j"].get("job_id") or r["j"].get("url")) for r in rows}
    top15 = [t for t in load("top15.json", []) if t["id"] in here]
    waiting = [w for w in load("waiting.json", []) if in_places({**w, "country": w.get("country_iso")})]
    more = "--more" in sys.argv
    limit = max(SHOW, int(load("shown.json", {}).get("limit") or 0)) if more else SHOW
    keep, per_co = shown_of(rows, {t["id"] for t in top15}, limit, more)
    out = []
    for r in keep:
        jid = str(r["j"].get("job_id") or r["j"].get("url"))
        first = seen.setdefault(jid, today)
        out.append({**entry(r, companies), "first_seen": first, "is_new": first == today})
    requirements.attach(out, raw["jobs"], FACTS)
    (DATA / "seen.json").write_text(json.dumps(seen, indent=0), encoding="utf-8")
    payload = {
        "updated": (load_site().get("updated") if more else None) or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "fetched_at": raw["fetched_at"],
        "searches": raw["searches"],
        "cost_usd": raw["cost_usd"],
        "scanned": len(raw["jobs"]),
        "matched": (raw.get("open") or {}).get("matched"),
        "listed": (raw.get("open") or {}).get("listed"),
        "more": {"ready": sum(map(good, rows)) - len(keep), "unread": len(waiting)},
        "web": raw.get("web"),
        "picks": load("picks.json", []),
        "top15": top15,
        "growth": {k: v for k, v in load("growth.json", {}).items() if k.lower() in per_co},
        "profile": {
            k: P.get(k) for k in ("name", "first_name", "looking_for", "level", "languages_label", "places_label", "role_labels", "buckets", "picks_per_bucket")
        },
        "preferences": P.get("preferences"),
        "matrix": {"criteria": [{"id": k, "label": l, "weight": WEIGHTS[k]} for k, l in CRITERIA], "priorities": PREF["priorities"]},
        "pool": {str(r["j"].get("job_id") or r["j"].get("url")): r["sc"] for r in rows if good(r)},
        "jobs": out,
        "own": own_jobs(),
    }
    requirements.doors(payload, raw["jobs"], FACTS)
    (SITE / "jobs.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote site/jobs.json: {len(out)} jobs at {len(per_co)} companies (of {len(raw['jobs'])} scanned), top picks={len(top15)}")


if __name__ == "__main__":
    main()
