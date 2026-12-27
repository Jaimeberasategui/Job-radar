"""People to reach out to for each pick: who joined that company recently; if nobody did, who works there in the same kind
of job, or recruits for it; and if the company has nobody listed, who does that job at a similar company or elsewhere.

  data/top15.json -> data/people.json  {job_id: {company, kind, checked, people: [{id, name, title, company, domain, since,
                                        before, country, linkedin, note, email?, email_checked?, email_valid?, email_paid?}]}}

kind: "joined"  started at this company in the last 6 months
      "colleague" listed at this company now in the same kind of role (start date unknown)
      "hiring"  recruits for this company
      "similar" same kind of role at another company on this person's list, started in the last 12 months
      "role"    same kind of role in the same country, started in the last 12 months
      "none"    nobody found
Start dates come from Crustdata (through treg): $0.009 per person returned, nothing when a search finds nobody. Colleagues
and recruiters come from QuickEnrich (through treg), which is free, so people are still found with an empty balance. A work email is looked up only when the person asks for it, one at a time.
Nothing is ever sent.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from .steps import NO_FACTS, S, arr, load, obj, save

ROOT = Path(__file__).resolve().parent.parent
SEARCH = "crustdata.people.search"
FREE_SEARCH = "quickenrich.people.search"
EMAIL = "treg.people.email.find"
USD_PER_PERSON = 0.009
PER_PICK = 2
BUDGET_USD = float(os.environ.get("RADAR_PEOPLE_BUDGET", "0.30"))  # hard stop for one run
EMAIL_MAX_USD = 0.03  # one email lookup never costs more than this
JOINED_DAYS, NEARBY_DAYS, KEEP_DAYS = 183, 365, 30
CUR = "experience.employment_details.current."
FILE_LOCK = threading.Lock()


class PeopleError(RuntimeError):
    """Something the person can act on, in plain words."""


class NoCredit(PeopleError):
    """The treg balance is too low for a paid search. Free ones still work."""


# ---------------------------------------------------------------- treg
def _treg_bin():
    here = Path.home() / ".local" / "bin"
    return os.environ.get("TREG_BIN") or shutil.which("treg") or next((str(p) for p in (here / "treg.exe", here / "treg") if p.exists()), None)


def treg(endpoint, body, max_usd=None, skip=None):
    """One POST through the treg CLI. skip: providers already asked, comma-separated. Returns (result, usd, info). Raises PeopleError when treg can't run or is out of credit."""
    exe = _treg_bin()
    if not exe:
        raise PeopleError("treg isn't installed, and it does the people search. See the README, step 1.")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(body, fh)
    cmd = [exe, "--json", "call", endpoint, "--method", "POST", "--data", f"@{fh.name}"]
    if max_usd:
        cmd += ["--header", f"X-Treg-Route-Max-Cost: {max_usd}"]
    if skip and re.fullmatch(r"[\w.,-]+", skip):
        cmd += ["--header", f"X-Treg-Route-Exclude: {skip}"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=45, env={**os.environ, "TREG_NO_AUTO_UPDATE": "1"})
    except subprocess.TimeoutExpired:
        raise PeopleError("The search took too long. Try again in a minute.") from None
    finally:
        os.unlink(fh.name)
    out = p.stdout.decode("utf-8", errors="replace").strip()
    try:
        doc = json.loads(out.splitlines()[-1])
    except (IndexError, ValueError):
        doc = {}
    info = doc.get("_treg") or {}
    status = info.get("http_status") or 0
    if not info or status >= 400:
        text = (out + p.stderr.decode("utf-8", errors="replace"))[-600:]
        if status == 402 or re.search(r"insufficient|out of credit|top up|balance", text, re.I):
            raise NoCredit("Nobody turned up in the sources open to you now. More open up when your treg account is topped up.")
        raise PeopleError(f"The search service answered with an error ({status or 'no answer'}).")
    return doc.get("result") or {}, (info.get("charged_micro") or 0) / 1e6, info


# ---------------------------------------------------------------- reading the answers
def _root(url):
    """'https://www.acme.co.uk/x' and 'acme.co.uk' -> the bare host, without www."""
    return re.sub(r"^www\.", "", re.sub(r"^https?://", "", (url or "").lower()).split("/")[0].split("?")[0])


def same_company(job, domain, name=""):
    host = _root(job.get("company_website"))
    if domain and host:
        return host == domain or host.endswith("." + domain) or domain.endswith("." + host)
    return bool(name) and (job.get("name") or "").strip().lower() == name.strip().lower()


def person_of(p, since, domain=None, name=""):
    """One search row as the few fields we keep, or None if it doesn't show what we say about the person:
    a current job that started after `since` (at that company, when one is given), and not a move inside it."""
    jobs = (p.get("experience") or {}).get("employment_details") or {}
    cur, past = jobs.get("current") or [], jobs.get("past") or []
    fits = [j for j in cur if (j.get("start_date") or "")[:10] >= since and (not domain or same_company(j, domain, name))]
    if not fits:
        return None
    job = max(fits, key=lambda j: j["start_date"])
    dom, co = _root(job.get("company_website")), job.get("name") or ""
    earlier = [j for j in cur + past if j is not job and (j.get("start_date") or "") < job["start_date"]]
    if any(same_company(j, dom, co) or (j.get("name") or "").strip().lower() == co.strip().lower() for j in earlier):
        return None  # already worked there: a promotion, not someone who just joined
    b = p.get("basic_profile") or {}
    url = ((p.get("social_handles") or {}).get("professional_network_identifier") or {}).get("profile_url") or ""
    if not b.get("name") or not url.startswith("https://"):
        return None
    prev = max(past, key=lambda j: j.get("end_date") or j.get("start_date") or "", default=None)
    return {
        "id": str(p.get("crustdata_person_id") or url),
        "name": b["name"],
        "title": job.get("title") or b.get("current_title") or "",
        "company": co,
        "domain": dom,
        "since": job["start_date"][:7],
        "before": f"{prev['title']} at {prev['name']}" if prev and prev.get("title") and prev.get("name") else "",
        "country": (b.get("location") or {}).get("country") or "",
        "linkedin": url,
    }


PAST = re.compile(r"\b(former|ex|retired|advisor|adviser|investor|board member)\b", re.I)
SENIOR = re.compile(r"\b(chief|c[efotmp]o|founder|co-founder|president|vp|svp|evp|vice|director|head)\b", re.I)
RECRUITS = re.compile(r"recruit|talent|\bHR\b|human resources", re.I)
RECRUITERS = ["Talent Acquisition", "Recruiter", "Talent Partner"]


def colleague_of(p, pick, kind="colleague"):
    """One row of the free search as the fields we keep, or None. It says where someone works, not since when."""
    host, link, title = _root(p.get("company_url")), p.get("employee_linkedin") or "", (p.get("title") or "").strip()
    name = " ".join(x.strip() for x in (p.get("first_name"), p.get("last_name")) if x and x.strip() and x != "N/A")
    here = bool(pick["domain"]) and same_company({"company_website": host}, pick["domain"])
    if here == (kind == "similar") or not host or " " not in name or not title or PAST.search(title):
        return None
    if kind != "hiring" and RECRUITS.search(title) and not RECRUITS.search(pick["title"]):
        return None  # "Strategy Recruitment" hires for the job, it isn't the job
    title = title.split(" | ")[0].strip()
    if not re.match(r"https://([a-z]+\.)?linkedin\.com/in/", link):
        return None
    if title == title.lower():
        title = " ".join(w if w in ("and", "of", "the", "for", "to", "in", "at") else w[:1].upper() + w[1:] for w in title.split())
    where = (p.get("locality") or "").split(",")[-1].strip()
    return {
        "id": f"qe{p.get('emp_id') or link}",
        "name": name.title() if name in (name.lower(), name.upper()) else name,
        "title": title,
        "company": (p.get("company_name") or host) if kind == "similar" else pick["company"],
        "domain": host,
        "since": "",
        "before": "",
        "country": where.title() if where not in ("", "N/A") else "",
        "linkedin": link,
    }


# ---------------------------------------------------------------- searching
def _cond(field, op, value):
    return {"field": field, "type": op, "value": value}


def _title_filter(titles):
    c = [_cond(CUR + "title", "(.)", t) for t in titles]
    return c[0] if len(c) == 1 else {"op": "or", "conditions": c}


def searches(pick, today):
    """The searches to try for one pick, best first. The first that finds someone ends the list."""
    joined, nearby = (today - timedelta(days=JOINED_DAYS)).isoformat(), (today - timedelta(days=NEARBY_DAYS)).isoformat()
    title = [_title_filter(pick["titles"])] if pick["titles"] else []
    country = [_cond("basic_profile.location.country", "=", pick["country"])] if pick["country"] else []
    out = []
    if pick["domain"]:
        at = [_cond(CUR + "company_website_domain", "=", pick["domain"]), _cond(CUR + "start_date", "=>", joined)]
        for extra in (title + country, title, country, []):
            if at + extra not in [x[2] for x in out]:
                out.append(("joined", joined, at + extra))
    if title and pick["peers"]:
        near = [_cond(CUR + "company_website_domain", "in", pick["peers"]), _cond(CUR + "start_date", "=>", nearby)] + title
        out += [("similar", nearby, near + country)] + ([("similar", nearby, near)] if country else [])
    if title and country:
        out.append(("role", nearby, [_cond(CUR + "start_date", "=>", nearby)] + title + country))
    return out


class Budget:
    """What one run may still spend. Each search sets its highest possible price aside first, so searches running at
    the same time can't go over the limit together."""

    def __init__(self, usd):
        self.left, self.spent, self.lock = usd, 0.0, threading.Lock()
        self.empty = None  # why paid searches stopped, once treg has said the balance is too low

    def hold(self, usd):
        with self.lock:
            if self.left < usd - 1e-9:
                return False
            self.left -= usd
            return True

    def settle(self, held, usd):
        with self.lock:
            self.left += held - usd
            self.spent += usd


def find_for(pick, today, call, budget):
    """(kind, people) for one pick: who joined, then who works there (free), then who does that job elsewhere.
    kind is None when the limit or the balance stopped a search and nobody was found."""
    paid = searches(pick, today)
    problems = []

    def attempt(fn, *a):
        try:
            return fn(*a)
        except NoCredit as e:
            budget.empty = str(e)
            return None, []
        except PeopleError as e:
            problems.append(e)
            return "none", []

    steps = [
        (_paid, pick, [s for s in paid if s[0] == "joined"], call, budget),
        (_free, pick, call),
        (_paid, pick, [s for s in paid if s[0] != "joined"], call, budget),
    ]
    stopped = False
    for step in steps:
        kind, people = attempt(*step)
        if people:
            return kind, people
        stopped = stopped or kind is None
    if problems:
        raise problems[0]
    return (None if stopped else "none"), []


def _free(pick, call):
    """People listed at the company now: same kind of role first, then whoever recruits for it, then the same role at a
    similar company. Costs nothing."""
    own = [pick["domain"]] if pick["domain"] else []
    for kind, titles, at in (("colleague", pick["titles"], own), ("hiring", RECRUITERS, own), ("similar", pick["titles"], pick["peers"])):
        if not titles or not at:
            continue
        res, _, _ = call(FREE_SEARCH, {"company_url": {"include": at, "exclude": []}, "title": {"include": titles, "exclude": []}, "per_page": 25})
        got = {}
        for row in res.get("data") or []:
            p = colleague_of(row, pick, kind)
            if p:
                got.setdefault(p["linkedin"].lower().rstrip("/"), p)
        # someone in the job's country and near its level is the likeliest to answer
        near = lambda p: (bool(SENIOR.search(p["title"])), bool(pick["country"]) and p["country"].lower() != pick["country"].lower())  # noqa: E731
        if got:
            return kind, sorted(got.values(), key=near)[:PER_PICK]
    return "none", []


def _paid(pick, tries, call, budget):
    most = USD_PER_PERSON * PER_PICK
    here = lambda p: same_company({"company_website": p["domain"], "name": p["company"]}, pick["domain"], pick["company"])  # noqa: E731
    for kind, since, conds in tries:
        if budget.empty or not budget.hold(most):
            return None, []
        usd = 0.0
        try:
            res, usd, _ = call(SEARCH, {"filters": {"op": "and", "conditions": conds}, "limit": PER_PICK})
        finally:
            budget.settle(most, usd)
        got = {}
        for row in res.get("profiles") or []:
            p = person_of(row, since, pick["domain"] if kind == "joined" else None, pick["company"])
            if p and (kind == "joined" or not here(p)):
                got[p["id"]] = p
        if got:
            return kind, list(got.values())
    return "none", []


# ---------------------------------------------------------------- Claude: job titles to look for, and a first note
def plain_titles(title):
    """What to look for when Claude can't be asked: the job title without its level, team or contract."""
    t = re.split(r"\s[-–—|/:]\s|[,(:|]", title)[0]
    t = re.sub(r"\b(junior|senior|jr|sr|graduate|entry[- ]level|associate|intern(ship)?|trainee|lead|founding|staff|principal|i{1,3})\b\.?", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip()
    return [t] if len(t) > 2 else []


TITLES_SCHEMA = obj({"picks": arr(obj({"id": S, "titles": arr(S), "country": S}))})
NOTES_SCHEMA = obj({"notes": arr(obj({"key": S, "note": S}))})


def _titles(picks):
    from .llm import SMALL_MODEL, ask_json

    system = """For each job, say how to find people doing the same kind of work.
titles: 2 or 3 short phrases that appear inside the job titles of people in that function, without seniority, contract
type or place ("Data Analyst", "Analytics"; "Registered Nurse", "Nursing"). If people in that country often write the
title in the local language, make one of them that. Never a single vague word like "Manager", "Associate" or "Intern".
country: the job's country as an English name ("Spain", "United Kingdom"), or "" if it is remote or unclear."""
    msg = "\n".join(json.dumps({"id": p["id"], "title": p["title"], "company": p["company"], "location": p["location"]}, ensure_ascii=False) for p in picks)
    out = ask_json(system, msg, TITLES_SCHEMA, effort="low", max_tokens=8000, label="who to look for", model=SMALL_MODEL)
    return {x["id"]: x for x in out["picks"]}


def _notes(pdir, rows):
    """A short LinkedIn note per person, from the CV and what the search returned. rows: [(key, pick, kind, person)]"""
    from .llm import SMALL_MODEL, ask_json

    prof, cv = load(pdir / "data" / "profile.json", {}), load(pdir / "data" / "cv_base.json", {})
    system = f"""Write the first LinkedIn note {prof.get("first_name") or "the candidate"} could send to each person. {NO_FACTS}
At most 280 characters, first person, plain and friendly, no flattery, no exclamation marks. Never ask for a job or a referral.
kind "joined": they started recently at the company the candidate is applying to; say you're applying there and ask one
question about how they found joining or the team. kind "colleague": they work there in a similar role, start date unknown;
say you're applying there and ask one question about the work or the team. kind "hiring": they recruit for that company; name
the role in "applying_for" and ask one question about the team or what matters most in it. kind "similar" or "role": they do a similar job elsewhere; ask one question about the work or how they
got into it, and don't say the candidate is applying to their company. Mention one CV fact that fits. Use the person's first
name. Write in English unless the job title is clearly in another language. Say nothing about the person beyond the data given."""
    people = [
        {
            "key": k,
            "kind": kind,
            "candidate_applies_to": pick["company"],
            "applying_for": pick["title"],
            "name": p["name"],
            "title": p["title"],
            "company": p["company"],
            "started": p["since"],
            "before": p["before"],
        }
        for k, pick, kind, p in rows
    ]
    msg = f"CV:\n{json.dumps(cv.get('sections', []), ensure_ascii=False)}\n\nPeople, one JSON per line:\n" + "\n".join(
        json.dumps(x, ensure_ascii=False) for x in people
    )
    out = ask_json(system, msg, NOTES_SCHEMA, effort="medium", max_tokens=16000, label="first notes", model=SMALL_MODEL)
    return {x["key"]: x["note"].strip() for x in out["notes"] if len(x["note"].strip()) <= 300}


def plain_note(pick, kind, p):
    """The note used when Claude's is missing or too long for LinkedIn."""
    first = p["name"].split()[0]
    if kind == "joined":
        return f"Hi {first}, I'm applying to {pick['company']} and saw you joined recently. How have you found the team so far? I'd be glad to hear what the first months were like."
    if kind == "colleague":
        return f"Hi {first}, I'm applying to {pick['company']} and saw you do similar work there. What does a typical week look like, and what do you enjoy most about the team?"
    if kind == "hiring":
        return f"Hi {first}, I'm applying to a role at {pick['company']} and saw you work on hiring there. What matters most to the team in this position?"
    return f"Hi {first}, I'm looking for my next role in the kind of work you do at {p['company']}. How did you get into it, and what does a typical week look like?"


# ---------------------------------------------------------------- the step
def picks_of(pdir, ids=None):
    """The picks with what a search needs: domain, place, and other companies of the same kind on the person's list."""
    data, shared = pdir / "data", ROOT / "shared"
    top = load(data / "top15.json", [])
    cos, growth = load(shared / "companies.json", {}), load(shared / "growth.json", {})
    listed = [r for rows in load(data / "shortlist.json", {}).values() for r in rows]
    site = load(pdir / "site" / "jobs.json", {}) or {}  # has every job's place, also when the shortlist is from a later search
    where = {r["id"]: r["location"] for r in [*site.get("jobs", []), *listed] if r.get("location")}

    def domain(co):
        d = (growth.get(co) or {}).get("domain") or (cos.get(co) or {}).get("domain")
        return "" if re.search(r"(google|linkedin|facebook|instagram|wix|business\.site)\.", d or "") else d or ""

    kind = lambda co: (cos.get(co) or {}).get("type", "other")  # noqa: E731
    same = {}
    for co in dict.fromkeys([t["company"] for t in top] + [r["company"] for r in listed]):
        if domain(co):
            same.setdefault(kind(co), []).append(co)
    out = [
        {
            "id": t["id"],
            "company": t["company"],
            "title": t["title"],
            "rank": t.get("rank", 9),
            "location": where.get(t["id"], ""),
            "domain": domain(t["company"]),
            "titles": [],
            "country": "",
            "peers": list(dict.fromkeys(domain(c) for c in same.get(kind(t["company"]), []) if c != t["company"]))[:40],
        }
        for t in top
        if ids is None or t["id"] in ids
    ]
    return sorted(out, key=lambda p: p["rank"])


def find(pdir, ids=None, today=None, call=treg, picks=None):
    """Fill data/people.json for the picks (all, or just `ids`) not looked up in the last month. Returns what it added."""
    from . import llm

    today = today or date.today()
    path = pdir / "data" / "people.json"
    known = load(path, {})
    fresh = (today - timedelta(days=KEEP_DAYS)).isoformat()
    # asked for by name: an earlier search that found nobody is worth another try
    todo = [p for p in (picks or picks_of(pdir, ids)) if known.get(p["id"], {}).get("checked", "") < fresh or (ids and not known[p["id"]]["people"])]
    if not todo:
        return {}
    try:
        want = _titles(todo)
    except llm.LLMError as e:
        print(f"  job titles used as they are: {e}")
        want = {p["id"]: {"titles": plain_titles(p["title"]), "country": p["location"].split(",")[-1].strip() if "," in p["location"] else ""} for p in todo}
    for p in todo:
        w = want.get(p["id"], {})
        p["titles"] = [t.strip() for t in w.get("titles", []) if len(t.strip()) > 2][:3]
        p["country"] = (w.get("country") or "").strip()
    budget, added, stopped = Budget(BUDGET_USD), {}, None

    def one(p):
        try:
            return p, *find_for(p, today, call, budget), None
        except PeopleError as e:
            return p, None, [], str(e)

    how = {
        "joined": "joined recently",
        "colleague": "in a similar role there",
        "hiring": "recruiting there",
        "similar": "at similar companies",
        "role": "in the same role elsewhere",
    }
    with ThreadPoolExecutor(max_workers=5) as pool:
        for p, kind, people, err in pool.map(one, todo):
            if kind is None:
                stopped = err or budget.empty or stopped or "This search reached its limit before anyone turned up. Try again to look further."
                continue
            added[p["id"]] = {"company": p["company"], "kind": kind, "checked": today.isoformat(), "people": people}
            print(f"  {p['company']}: " + (f"{len(people)} {how[kind]}" if people else "nobody found"))
    if budget.spent:
        llm.costs.add(pdir / "data", "people to reach out to (treg)", budget.spent)
    by = {p["id"]: p for p in todo}
    rows = [(f"{jid}/{x['id']}", by[jid], e["kind"], x) for jid, e in added.items() for x in e["people"]]
    if rows:
        try:
            notes = _notes(pdir, rows)
        except llm.LLMError as e:  # the people are paid for: a plain note is better than losing them
            print(f"  plain notes used: {e}")
            notes = {}
        for k, pick, kind, x in rows:
            x["note"] = notes.get(k) or plain_note(pick, kind, x)
    with FILE_LOCK:
        save(path, {**load(path, {}), **added})
    if stopped:
        print(f"  {stopped}")
        if not added:
            raise PeopleError(stopped)
    return added


def find_email(pdir, job_id, person_id, paid=False, call=treg):
    """Look up one person's work email. The free sources come first; when they have nothing, `email_paid` says what the
    paid ones would cost, and they are asked only with paid=True. Returns the updated person."""
    from . import llm

    path = pdir / "data" / "people.json"
    p = _person(load(path, {}), job_id, person_id)
    if p.get("email_checked") and not (paid and p.get("email_paid")):
        return p
    body = {"linkedin_url": p["linkedin"], "full_name": p["name"], **({"domain": p["domain"]} if p.get("domain") else {})}
    if paid:
        res, usd, _ = call(EMAIL, body, EMAIL_MAX_USD, p.get("email_skip"))
    else:
        res, usd, _ = call(EMAIL + ":free", body)
    if usd:
        llm.costs.add(pdir / "data", "work email (treg)", usd)
    out, more = res.get("output") or {}, res.get("_treg") or {}
    email = str(out.get("email") or "")
    email = email if re.fullmatch(r"[^@\s<>\"]+@[^@\s<>\"]+\.[a-zA-Z]{2,}", email) else ""
    with FILE_LOCK:
        doc = load(path, {})
        p = _person(doc, job_id, person_id)
        p.update(email=email, email_checked=date.today().isoformat(), email_valid=out.get("verified") is True)
        for k in ("email_paid", "email_skip"):
            p.pop(k, None)
        cost = (more.get("stopped_before") or {}).get("estimated_cost_usd")
        if not email and not paid and more.get("paid_retry") and cost and cost <= EMAIL_MAX_USD:
            p["email_paid"] = round(cost, 4)
            p["email_skip"] = str(((more["paid_retry"].get("headers") or {}).get("X-Treg-Route-Exclude")) or "")
        save(path, doc)
    return p


def _person(doc, job_id, person_id):
    p = next((x for x in (doc.get(job_id) or {}).get("people", []) if x["id"] == person_id), None)
    if not p:
        raise PeopleError("That person isn't in your results any more. Reload the page.")
    return p
