"""Score raw LinkedIn postings against one person's profile (people/<slug>/data/profile.json).

  python build.py --person <slug> --candidates   -> data/to_classify.json   companies behind the best jobs not yet in companies.json
  python build.py --person <slug> --shortlist    -> data/shortlist.json     top 10 per bucket (one list per bucket in profile.json) for research
  python build.py --person <slug>                -> site/jobs.json          jobs at the best 50 companies, with top15 (5 per bucket)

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
from common import DATA, SHARED, SITE, load as _load, profile  # noqa: E402
import requirements  # noqa: E402
import switches  # noqa: E402
from match import CRITERIA, FX, STAGE_TABLE, SYMBOL, clamp, combine, prefs, role_score, role_stems, weights  # noqa: E402

P = profile()
KEEP_COMPANIES, PER_COMPANY, CLASSIFY_POOL, SHORT_PER_BUCKET = P.get("keep_companies", 50), 3, 300, 9
LOC = {l["label"]: l for l in P["locations"]}
PREF = prefs(P)
WEIGHTS = weights(PREF)
STEMS = role_stems(PREF["roles"])
FACTS = requirements.cv_facts(_load(DATA / "cv_base.json", {}), P)
SHARED_FILES = {"companies.json", "growth.json", "salary.json"}


def load(name, default):
    return _load((SHARED if name in SHARED_FILES else DATA) / name, default)


CATEGORY_RULES = [
    ("Hybrid", r"founder'?s? associate|chief of staff|bizops|business operations|strategy (&|and) op|strategy & ops|"
               r"go[- ]to[- ]market|\bgtm\b|revenue operations|revops|product operations|growth|solutions engineer|"
               r"sales engineer|technical account|implementation|customer success engineer|ai operations|"
               r"business analyst|venture|special projects|program|consult|transformation|automation"),
    ("Product", r"product manager|product owner|\bapm\b|product analyst|product (strategy|specialist|associate)|product ops"),
    ("Developer", r"engineer|developer|software|full[- ]?stack|front[- ]?end|back[- ]?end|devops|\bsde\b|programmer|data scientist|machine learning|\bml\b"),
    ("Operations", r"operations|\bops\b|operat|analyst|associate|coordinator|planner|specialist"),
]
SENIOR_TITLE = (r"\b(senior|sénior|sr\.?|lead|head|principal|staff|director|directora|directeur|directrice|diretor|diretora|"
                r"direttore|vp|vice president|chief(?! of staff)|manager ii|manager iii|expert|experto|experta|jefe|jefa|"
                r"leiter|leiterin|gerente|consultant senior|responsable de departamento|abteilungsleiter)\b")
JUNIOR_TITLE = (r"\b(junior|júnior|jr\.?|associate|analyst|analista|graduate|graduado|graduada|entry|trainee|early career|"
                r"new grad|apm|assistant|asistente|assistente|auxiliar|ayudante|débutant|débutante|einsteiger|berufseinsteiger|"
                r"recién titulado|recien titulado|neolaureato)\b")
INTERN = (r"\b(intern|internship|prácticas|practicas|becario|becaria|beca|pasantía|pasantia|pasante|stage|stagiaire|"
          r"alternance|alternant|apprenti|werkstudent|working student|praktikum|praktikant|praktikantin|estágio|estagio|"
          r"estagiário|estagiaria|tirocinio|tirocinante|stagista|stagiair|apprentice|apprenticeship)\b")
STARTUP_TEXT = (r"start-?up|scale-?up|series [a-d]\b|seed (round|stage|funded)|pre-seed|venture[- ]backed|vc[- ]backed|"
                r"y ?combinator|backed by|fast[- ]growing|hyper-?growth|founded in 20[12]\d|early[- ]stage|founding team|"
                r"raised \$|raised €|million in funding")
CORP_TEXT = r"fortune 500|multinational|global leader|more than \d{2},?\d{3} (employees|people)|over \d{2},?\d{3} employees|listed on"
PUBLIC_TEXT = (r"\b(public sector|government|ministry|ministerio|ministère|ministerium|council|ayuntamiento|municipality|"
               r"municipal|hospital|nhs|health service|servicio de salud|clinic|clínica|university|universidad|université|"
               r"universität|school|colegio|escuela|école|schule|non-?profit|ngo|ong|charity|foundation|fundación|"
               r"fondation|stiftung|united nations|public administration|administración pública)\b")
AGENCY_NAME = r"recruit|staffing|talent|hays|randstad|adecco|michael page|page group|robert half|manpower|jobgether|hiring|headhunt|search partners|crossover|outsourc"
AGENCY_INDUSTRY = r"staffing and recruiting|human resources services"

PROFILE_PLUS = [tuple(x) for x in P.get("skills_plus", [])]
HEAVY_DEV = r"\b(java|kotlin|golang|\bgo\b|c\+\+|c#|\.net|rust|kubernetes|terraform|react native|ios|android|embedded)\b"
LANG_NAMES = {
    "en": "english|inglés|ingles|anglais|englisch|inglese|inglês", "es": "spanish|español|espanol|castellano|espagnol|spanisch",
    "fr": "french|français|francais|francés|frances|französisch", "de": "german|deutsch|alemán|aleman|allemand",
    "nl": "dutch|nederlands|neerlandés|néerlandais", "pt": "portuguese|português|portugues|portugués|portugais",
    "it": "italian|italiano|italien", "pl": "polish|polski|polaco", "sv": "swedish|svenska|sueco", "da": "danish|dansk",
    "no": "norwegian|norsk", "fi": "finnish|suomi", "cs": "czech|čeština", "ro": "romanian|română", "hu": "hungarian|magyar",
    "el": "greek|ελληνικά", "tr": "turkish|türkçe", "ru": "russian|русский", "uk": "ukrainian", "ar": "arabic|árabe|arabe",
    "he": "hebrew", "hi": "hindi", "zh": "chinese|mandarin|cantonese|中文", "ja": "japanese|日本語", "ko": "korean|한국어",
    "ca": "catalan|català|catalán", "eu": "basque|euskera", "gl": "galician|galego",
}
NEED = (r"(fluent|native|excellent|proficient|business[- ]level|full professional|verhandlungssicher|fließend|courant|"
        r"nativo|nativa|fluido|fluida|dominio|imprescindible|obligatorio|required|mandatory|exigé|obrigatório)")
AFTER = (r"(fluent|fluency|native|c1|c2|required|mandatory|essential|obligatorio|imprescindible|zwingend|exigé|obrigatório|"
         r"fluido|fluida|courant|fließend|nativo|nativa|verhandlungssicher)")
NAMED = re.compile(r"\b(?:%s)\b" % "|".join(n for c, n in LANG_NAMES.items() if c not in P.get("languages", [])))
LANG_GATE = [(r"%s[^.]{0,40}\b(%s)\b|\b(%s)\b[^.]{0,25}%s" % (NEED, names, names, AFTER), "needs " + names.split("|")[0].title(), set(names.split("|")))
             for code, names in LANG_NAMES.items() if code not in P.get("languages", [])]
GERMAN_WORDS = r"\b(und|wir|sie|für|mit|deine|unser|erfahrung|kenntnisse)\b"
DUTCH_WORDS = r"\b(jij|wij|voor|ervaring|kennis|onze|bent|werkzaamheden)\b"
CUR_RX = r"(€|£|us\$|c\$|a\$|r\$|mx\$|s\$|\$|₹|¥|zł|kr|chf|fr\.|" + "|".join(c.lower() for c in FX) + r")"


def years_required(text):
    hits = re.findall(r"(\d{1,2})\s*(?:\+|-|–|to|a)?\s*\d{0,2}\s*\+?\s*(?:years|year|yrs|años|año|ans|jahre)", text.lower())
    nums = [int(h) for h in hits if 0 < int(h) < 15]
    return min(nums) if nums else None


def salary_eur(job):
    """Annual salary range in EUR thousands from the salary field or the description, else None (any currency in FX)."""
    text = " ".join(str(x) for x in (job.get("salary"), (job.get("description") or "")[:4000]) if x and x != "None")
    num = r"(\d{1,3}(?:[.,\s'’]\d{2,3})*[.,\s'’]\d{3}|\d{2,4})(?:\s?(k|mil|000))?"
    rx = re.compile(CUR_RX + r"?\s?" + num + r"\s?" + CUR_RX + r"?\s?(?:-|–|to|a|bis|à|até)\s?" + CUR_RX + r"?\s?" + num
                    + r"\s?" + CUR_RX + "?", re.I)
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
        monthly = 0.3 <= lo_k <= 15 and lo_k <= hi_k <= 20 and re.search(r"month|mes|mois|monat|mês|/m\b", text[m.end():m.end() + 25], re.I)
        after = text[m.end():m.end() + 25]
        hourly = hi_k <= 0.25 and re.search(r"hour|/h\b|/hr\b|\bhr\b|hora|heure|stunde", after, re.I)
        if monthly:
            lo_k, hi_k = lo_k * 12, hi_k * 12
        elif hourly:
            lo_k, hi_k = lo_k * 2000, hi_k * 2000  # about 2,000 paid hours a year
        floor = 2 if FX[code] < 0.05 else 8  # yearly pay can be low in euros where the currency is weak
        if floor <= lo_k <= 400 and lo_k <= hi_k <= 500:
            return round(lo_k), round(hi_k)
    return None


FAMILIES = [(f[0], f[1]) for f in P.get("role_families", []) if f and len(f) == 2]


def categorize(title):
    """Which of the person's role families a title belongs to ("Other" = none of them).
    Profiles from before role families existed fall back to the original tech/business families."""
    t = title.lower()
    for name, rx in (FAMILIES or CATEGORY_RULES):
        if re.search(rx, t):
            return name
    if FAMILIES and any(len(s & {w[:5] for w in re.findall(r"[^\W\d_]+", t)}) == len(s) for s in STEMS):
        return FAMILIES[0][0]
    return "Other"


def company_guess(job):
    low = (job.get("company") or "").lower()
    ind, desc = (job.get("industries") or "").lower(), (job.get("description") or "").lower()
    if re.search(AGENCY_NAME, low) or re.search(AGENCY_INDUSTRY, ind):
        return "agency"
    if re.search(PUBLIC_TEXT, low) or re.search(r"government administration|hospitals and health care|"
                                                  r"higher education|primary and secondary education|non-?profit", ind):
        return "public"
    if re.search(CORP_TEXT, desc):
        return "corporate"
    if re.search(STARTUP_TEXT, desc):
        return "startup"
    return "other"


def bucket_of(job, remote, hybrid):
    b = LOC.get(job["region"], {}).get("bucket", "europe")
    if b != "remote" and b != P["buckets"][0]["id"] and (remote or hybrid):
        return "remote"
    return b


def score(job, companies, growth):
    """Score one job on the match matrix (see match.py). Returns the weighted total and the parts."""
    title, desc = job.get("title") or "", job.get("description") or ""
    tl, dl = title.lower(), desc.lower()
    why = []
    cat = categorize(title)
    if cat == "Hybrid" and not FAMILIES:
        why.append("tech × business")
    # cv: skills, seniority, years, languages
    cv = 45
    if re.search(INTERN, tl):
        if PREF["level"] == "internship":
            cv += 10; why.append("internship")
        else:
            cv -= 35; why.append("internship")
    if re.search(SENIOR_TITLE, tl):
        cv -= 20 if PREF["level"] == "experienced" else 35; why.append("senior title")
    elif re.search(JUNIOR_TITLE, tl):
        cv += 4 if PREF["level"] == "experienced" else 10; why.append("junior-friendly title")
    sen = (job.get("seniority") or "").lower()
    cv += {"entry level": 6, "associate": 6, "director": -30, "executive": -30, "mid-senior level": -6}.get(sen, 0)
    yrs = years_required(desc)
    have = P.get("years_experience", 1)
    if yrs is not None:
        if yrs <= have + 1:
            cv += 8; why.append(f"asks {yrs}+ yr")
        elif yrs == have + 2:
            cv -= 8; why.append(f"asks {yrs}+ yrs")
        else:
            cv -= 25; why.append(f"asks {yrs}+ yrs")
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
            cv -= 45; gated = True; why.insert(0, label); break
    else:
        sample = dl[:1500]
        if "de" not in P.get("languages", []) and len(re.findall(GERMAN_WORDS, sample)) > 12:
            cv -= 35; gated = True; why.insert(0, "posting in German")
        elif "nl" not in P.get("languages", []) and len(re.findall(DUTCH_WORDS, sample)) > 10:
            cv -= 35; gated = True; why.insert(0, "posting in Dutch")
    # what the ad says it needs, against what the CV shows
    cv = clamp(cv)
    # (skipped where it can't matter: outside the person's roles, or in a language they don't speak)
    needs = requirements.compare(job, FACTS) if cat != "Other" and not gated else None
    pts = requirements.rank_points(needs, FACTS) if needs else None
    if pts is not None:
        cv += pts
        why.append(f"CV shows {needs['met']} of {needs['total']} must-haves")
    # role
    role = role_score(title, desc, cat, STEMS)
    name = job.get("company") or ""
    avoid_hit = next((w for w in PREF["avoid"] if w in (tl + " " + name.lower() + " " + (job.get("industries") or "").lower())), None)
    if avoid_hit:
        role = 0; why.insert(0, f"you said avoid: {avoid_hit}")
    # place
    blob = (job.get("location") or "") + " " + dl[:2500]
    remote = bool(re.search(r"\bremote\b|remoto|teletrabajo|work from home|fully distributed", blob))
    hybrid = bool(re.search(r"\bhybrid\b|híbrido|hibrido", blob))
    loc = LOC.get(job["region"], {})
    if remote and PREF["remote"]:
        place = 90
    elif loc.get("bucket") == P["buckets"][0]["id"]:
        place = min(100, 70 + 3 * loc.get("boost", 0))
    elif loc.get("bucket") == "remote":
        place = 55
    else:
        place = 65 + (10 if hybrid else 0)
    # stage
    known = companies.get(name) or {}
    ctype = known.get("type") or company_guess(job)
    stage = STAGE_TABLE[PREF["stage"]].get(ctype, 50)
    startup_recruiter = ctype == "agency" and re.search(r"startup|scale-up|venture", known.get("note", ""), re.I)
    if startup_recruiter:
        stage = 70; why.insert(0, "recruiter for a startup")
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
            s += 2; why.append("fresh")
    except ValueError:
        pass
    return clamp(s), cat, ctype, why, remote, hybrid, yrs, sal, m


def must_haves(j):
    r = requirements.compare(j, FACTS)
    must = [i for i in r["items"] if i["must"]]
    if not must or not FACTS["readable"]:
        return None
    return {"on_cv": [i["label"] for i in must if i["status"] == "met"], "close": [i["label"] for i in must if i["status"] == "close"],
            "not_on_cv": [i["label"] for i in must if i["status"] == "missing"]}


def scored_jobs():
    raw = load("raw.json", None)
    companies, growth = load("companies.json", {}), load("growth.json", {})
    rows, dupes = [], set()
    if not switches.linkedin():  # an earlier search may still hold LinkedIn jobs: they are left out, not deleted
        raw["jobs"] = [j for j in raw["jobs"] if j.get("source", "linkedin") != "linkedin"]
    for j in raw["jobs"]:
        key = ((j.get("title") or "").lower().strip(), (j.get("company") or "").lower().strip())
        if key in dupes:
            continue
        dupes.add(key)
        sc, cat, ctype, why, remote, hybrid, yrs, sal, m = score(j, companies, growth)
        rows.append(dict(sc=sc, m=m, cat=cat, ctype=ctype, why=why, remote=remote, hybrid=hybrid, yrs=yrs, sal=sal, j=j,
                         bucket=bucket_of(j, remote, hybrid)))
    rows.sort(key=lambda r: -r["sc"])
    return raw, companies, rows


def main():
    raw, companies, rows = scored_jobs()
    if "--candidates" in sys.argv:
        todo = {}
        for r in rows[:CLASSIFY_POOL]:
            j, name = r["j"], (r["j"].get("company") or "").strip()
            if name and name not in companies and name not in todo:
                todo[name] = {"guess": r["ctype"], "industry": j.get("industries"), "title": j.get("title"),
                              "snippet": re.sub(r"\s+", " ", j.get("description") or "")[:260]}
        (DATA / "to_classify.json").write_text(json.dumps(todo, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(todo)} companies to classify -> data/to_classify.json")
        return
    if "--shortlist" in sys.argv:
        short = {b["id"]: [] for b in P["buckets"]}
        used = set()
        for r in rows:
            b = short[r["bucket"]]
            co = (r["j"].get("company") or "").lower()
            if r["cat"] != "Other" and r["sc"] >= 45 and len(b) < SHORT_PER_BUCKET and r["ctype"] != "agency" and co not in used:
                used.add(co)
                j = r["j"]
                b.append({"id": str(j.get("job_id")), "score": r["sc"], "title": j.get("title"), "company": j.get("company"),
                          "location": j.get("location"), "region": j.get("region"), "ctype": r["ctype"],
                          "domain": (companies.get(j.get("company") or "") or {}).get("domain"),
                          "salary_eur_k": r["sal"], "why": r["why"], "match": r["m"],
                          "must_haves": must_haves(j), "desc": requirements.digest(j), "url": j.get("url")})
        (DATA / "shortlist.json").write_text(json.dumps(short, ensure_ascii=False, indent=1), encoding="utf-8")
        for k, v in short.items():
            print(f"[{k}]")
            for x in v:
                print(f"  {x['score']:>3} {x['id']} {x['title'][:50]:<50} | {x['company'][:26]:<26} | {x['ctype']} | {x['salary_eur_k']}")
        return

    seen, today = load("seen.json", {}), date.today().isoformat()
    top15 = load("top15.json", [])
    must = {t["id"] for t in top15}
    out, per_co = [], {}
    for r in rows:
        j = r["j"]
        jid = str(j.get("job_id") or j.get("url"))
        co = (j.get("company") or "").strip().lower()
        if jid not in must:
            if r["cat"] == "Other" or r["sc"] < 40 or r["ctype"] == "agency":
                continue
            if co not in per_co and len(per_co) >= KEEP_COMPANIES or per_co.get(co, 0) >= PER_COMPANY:
                continue
        per_co[co] = per_co.get(co, 0) + 1
        first = seen.setdefault(jid, today)
        sal = j.get("salary")
        out.append({
            "id": jid, "title": j.get("title"), "company": j.get("company"), "location": j.get("location"),
            "region": j.get("region"), "bucket": r["bucket"], "url": j.get("url"), "posted": j.get("posted_on"), "source": j.get("source", "linkedin"),
            "category": r["cat"], "ctype": r["ctype"], "note": (companies.get(j.get("company") or "") or {}).get("note", ""),
            "score": r["sc"], "match": r["m"], "why": r["why"][:6], "remote": r["remote"], "hybrid": r["hybrid"], "years": r["yrs"],
            "seniority": j.get("seniority"), "industry": j.get("industries"),
            "salary": None if sal in (None, "None", "") else sal, "salary_eur_k": r["sal"],
            "desc": re.sub(r"\s+", " ", j.get("description") or "")[:900],
            "first_seen": first, "is_new": first == today,
        })
    requirements.attach(out, raw["jobs"], FACTS)
    (DATA / "seen.json").write_text(json.dumps(seen, indent=0), encoding="utf-8")
    payload = {
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "fetched_at": raw["fetched_at"], "searches": raw["searches"], "cost_usd": raw["cost_usd"],
        "scanned": len(raw["jobs"]), "web": raw.get("web"), "picks": load("picks.json", []), "top15": top15,
        "growth": {k: v for k, v in load("growth.json", {}).items() if k.lower() in per_co},
        "profile": {k: P.get(k) for k in ("name", "first_name", "looking_for", "level", "languages_label", "places_label",
                                         "role_labels", "buckets", "picks_per_bucket")},
        "preferences": P.get("preferences"),
        "matrix": {"criteria": [{"id": k, "label": l, "weight": WEIGHTS[k]} for k, l in CRITERIA],
                   "priorities": PREF["priorities"]},
        "pool": {str(r["j"].get("job_id") or r["j"].get("url")): r["sc"] for r in rows if r["cat"] != "Other" and r["sc"] >= 40 and r["ctype"] != "agency"},
        "jobs": out,
    }
    requirements.doors(payload, raw["jobs"], FACTS)
    (SITE / "jobs.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote site/jobs.json: {len(out)} jobs at {len(per_co)} companies (of {len(raw['jobs'])} scanned), top picks={len(top15)}")


if __name__ == "__main__":
    main()
