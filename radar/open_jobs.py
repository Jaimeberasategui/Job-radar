"""The main job source, free: the jobs on employers' own hiring systems (Greenhouse, Lever, Workday, SuccessFactors, ...) and on
EURES, the EU's job portal.

Finding: DuckDB searches the copy on disk (radar/job_list.py) by title and place, so what someone searches for is never sent
anywhere. Reading: the ad text comes from each chosen job's own public page; a page that is gone means the job is closed, so
it is left out. For the sources in radar/list_text.py it comes from the dataset. The matches not read yet wait in data/waiting.json until the person asks for more.
They join data/raw.json and are scored like every other job. Any failure here is printed and skipped.
RADAR_OPEN_JOBS=0 turns it off.
"""

import hashlib
import html
import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import roles  # noqa: E402
from places import ALSO, AREA, COUNTRY, COUNTRY_NAME, EU, clean_office, office_of  # noqa: E402

from . import job_list, list_text  # noqa: E402

MAX_JOBS = 800  # ads read per search, shared between the person's places
NEXT_JOBS = 300  # ads read each time they ask for more
WAITING = 4000  # matches kept for that
MOST = {"workday": 40, "oracle": 200, "successfactors": 200, "eures": 300}  # per batch. Workday soon answers "too many requests"; what it allows is respected
PER_COMPANY = 4
FEW = 150  # fewer matches than this: also look in the rest of the countries they chose
LISTS = 90  # seconds for the daily copy of the lists (about 20 on a normal connection)
SECONDS = 60  # then seconds for the ads themselves, never eaten up by slow lists; what arrived is kept
OLD_DAYS = 120  # an ad whose own page says it is older than this is left out

LEVEL_WORDS = {
    "junior",
    "graduate",
    "entry",
    "level",
    "trainee",
    "associate",
    "intern",
    "internship",
    "early",
    "career",
    "startup",
    "startups",
    "remote",
    "senior",
    "becario",
    "praktikum",
    "stage",
    "stagiaire",
    "the",
    "and",
    "of",
    "to",
    "in",
    "for",
    "de",
    "del",
    "la",
    "el",
    "en",
    "y",
    "et",
    "und",
    "du",
    "des",
    "le",
    "e",
    "di",
    "da",
    "do",
}
SENIOR = ["senior", "snr", "sr", "lead", "head", "director", "principal", "staff", "vp", "vice president", "manager", "president"]
# managers of accounts or things, not of people: fine for someone starting out
NOT_SENIOR = r"\b(account|customer success|client success|community|social media|content|case|key account) managers?\b"


def enabled():
    if os.environ.get("RADAR_OPEN_JOBS") == "0":
        return False
    try:
        import duckdb  # noqa: F401

        return True
    except ImportError:
        return False


def plain(s):
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if not unicodedata.combining(c))


def phrases(queries):
    """The words each search needs in a title: 'Junior Data Analyst' -> {data, analyst}. Level words are left to scoring."""
    out = []
    for q in queries:
        words = set(re.findall(r"[^\W_]+", plain(q).replace("'s", "")))
        need = words - LEVEL_WORDS or words
        if need and need not in out:
            out.append(need)
    return out


def usable(c, rx):
    """Rules from a CV are written by a model: one that DuckDB can't read must not break the search."""
    if not roles.usable(rx):
        return False
    try:
        c.execute("SELECT regexp_matches('x', $1)", [rx])
        return True
    except Exception:  # noqa: BLE001
        return False


def places(P):
    """[{label, bucket, cities, countries, remote, wider}] for each of the person's places."""
    out = []
    for l in P["locations"]:
        parts = [plain(x).strip() for x in l["linkedin"].split(",")]
        code = (l.get("country") or COUNTRY.get(parts[-1]) or "").upper()
        remote = l.get("bucket") == "remote"
        if "european union" in parts[0] or code == "EU" or parts[0] in ("europe", "european economic area"):
            countries = EU
        else:
            countries = [code] if code else []
        whole_country = l["whole"] if "whole" in l else parts[0] in COUNTRY or countries == EU
        cities = [] if whole_country else sorted(next((set(a) for a in ALSO if parts[0] in a), {parts[0]}))
        cities += sorted({AREA[c] for c in cities if c in AREA})
        if whole_country and not countries:
            continue
        out.append(
            {
                "label": l["label"],
                "bucket": l.get("bucket"),
                "cities": cities,
                "countries": countries,
                "remote": remote,
                "wider": False,
                "phrases": phrases(P["queries_" + l.get("queries", "core")]),
            }
        )
    return out


def around(where):
    """The rest of the countries of the cities they chose."""
    out, seen = [], {c for w in where if not w["cities"] and not w["remote"] for c in w["countries"]}
    for w in where:
        if w["cities"] and w["countries"] and w["countries"][0] not in seen:
            seen.add(w["countries"][0])
            out.append({**w, "label": COUNTRY_NAME.get(w["countries"][0], w["label"]), "cities": [], "wider": True})
    return out


def lit(s):
    return "'" + s.replace("'", "''") + "'"


def word_rx(words):
    return r"\b(" + "|".join(r"[\W_]+".join(re.escape(x) for x in w.split()) for w in words) + r")\b"


def title_sql(ph, rules=()):
    # re.escape on plain words is safe in DuckDB's RE2; \b keeps "ops" out of "shops"
    any_of = ["(" + " AND ".join(f"regexp_matches(t, {lit(word_rx([w]))})" for w in sorted(p)) + ")" for p in ph]
    any_of += [f"regexp_matches(t, {lit(rx)})" for rx in rules]
    return "(" + (" OR ".join(any_of) or "false") + ")"


def senior_sql(P):
    """Leaves out senior titles for people who aren't, but never the words of a role they asked for ("Project manager")."""
    pref = P.get("preferences") or {}
    level, years = pref.get("level") or "", P.get("years_experience") or 0
    if level in ("senior", "lead") or (years > 3 and level not in ("internship", "entry")):
        return ""
    asked = plain(" ".join([*pref.get("roles", []), *P.get("queries_core", [])]))
    words = [w for w in SENIOR if not re.search(rf"\b{w}s?\b", asked) and not (w == "manager" and level == "experienced")]
    return f"AND NOT regexp_matches(regexp_replace(t, {lit(NOT_SENIOR)}, '', 'g'), {lit(word_rx(words))})"


def place_sql(p):
    conds = []
    if p["countries"]:
        # some sources leave the country out: then the city name has to do
        inside = f"country_iso IN ({', '.join(lit(c) for c in p['countries'])})"
        conds.append(f"({inside} OR country_iso IS NULL OR country_iso = '')" if p["cities"] else inside)
    if p["cities"]:
        conds.append(f"regexp_matches(l, {lit(word_rx(p['cities']))})")
    if p["remote"]:
        conds.append("(is_remote OR regexp_matches(l || ' ' || t, '\\bremote\\b'))")
    return "(" + " AND ".join(conds) + ")"


def text_of(s):
    """Ad text with one requirement per line, from HTML or plain text."""
    s = s or ""
    if re.search(r"&lt;/?(p|li|ul|div|br|strong|h\d)\b", s):
        s = html.unescape(s)
    if re.search(r"</?(p|li|ul|div|br|strong|h\d)\b", s, re.I):
        s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
        s = re.sub(r"\s*\n\s*", " ", s)
        s = re.sub(r"(?i)<li[^>]*>", "\n- ", s)
        s = re.sub(r"(?i)<br\s*/?>|</?(p|div|ul|ol|h\d|tr|section)\b[^>]*>", "\n", s)
        s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s).replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*-\s*\n\s*", "\n- ", s)
    return re.sub(r"\s*\n\s*", "\n", s).strip()


def titles(P, where, files):
    """Every listed job in one of the places whose title fits, with "place" (its index in `where`) and "tier": 0 when it fits
    a role or search exactly, 1 when only a broad rule from the CV matched."""
    import duckdb

    c = duckdb.connect()
    try:
        c.execute("SET threads=4")
        fam = [(f[1], f[2] if len(f) > 2 else 0) for f in P.get("role_families", []) if len(f) >= 2 and usable(c, f[1])]
        exact, broad = [r for r, s in fam if s in (roles.EXACT, roles.BROAD)], [r for r, s in fam if s not in (roles.EXACT, roles.BROAD)]
        spot = " ".join(f"WHEN {place_sql(p)} THEN {i}" for i, p in enumerate(where))
        # every place shares the same words unless it is an older profile with its own list for other cities
        tier = " ".join(f"WHEN place = {i} AND {title_sql(p['phrases'], exact)} THEN 0" for i, p in enumerate(where))
        cur = c.execute(
            f"""
            SELECT * FROM (SELECT *, CASE {tier} WHEN {title_sql([], broad)} THEN 1 END AS tier FROM (
                SELECT *, CASE {spot} END AS place FROM (
                    SELECT {job_list.COLUMNS}, regexp_extract(filename, '([a-z_]+)[.]parquet$', 1) AS ats,
                           strip_accents(lower(title)) AS t, strip_accents(lower(coalesce(location, ''))) AS l
                    FROM read_parquet($1, filename=true) WHERE title IS NOT NULL AND company IS NOT NULL))
                WHERE place IS NOT NULL {senior_sql(P)}) WHERE tier IS NOT NULL""",
            [[f.as_posix() for f in files]],
        )
        cols = [d[0] for d in cur.description]
        return [{k: v for k, v in zip(cols, r) if k not in ("t", "l")} for r in cur.fetchall()]
    finally:
        c.close()


def listed(files):
    import duckdb

    with duckdb.connect() as c:
        return c.execute("SELECT count(*) FROM read_parquet($1)", [[f.as_posix() for f in files]]).fetchall()[0][0]


def public(url):
    """Only ordinary web addresses: the dataset must not be able to point this at the person's own network."""
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("not a public https address")
    for info in socket.getaddrinfo(u.hostname, 443, proto=socket.IPPROTO_TCP):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("not a public address")
    return url


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, public(newurl))


OPENER = urllib.request.build_opener(_Redirects)


def get(url, accept="text/html"):
    req = urllib.request.Request(public(url), headers={"User-Agent": "Mozilla/5.0 (compatible; job-radar)", "Accept": accept})
    with OPENER.open(req, timeout=8) as r:
        return r.read(3_000_000).decode("utf-8", "replace"), r.geturl()


def posting_data(page):
    """The page's schema.org JobPosting that has a description, or None."""
    for block in re.findall(r"(?is)<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page):
        try:
            d = json.loads(block, strict=False)
        except ValueError:
            continue
        todo = d if isinstance(d, list) else [d, *(d.get("@graph") or [])] if isinstance(d, dict) else []
        for x in todo:
            if isinstance(x, dict) and "JobPosting" in str(x.get("@type")) and x.get("description"):
                return x
    return None


def posting(page):
    """The description in a page's JobPosting data, or None."""
    x = posting_data(page)
    if not x:
        return None
    return "\n".join([str(x["description"]), *(x[k] for k in ("responsibilities", "qualifications", "experienceRequirements") if isinstance(x.get(k), str))])


def micro(page, prop):
    """The inner HTML of the element marked itemprop="<prop>" (how SuccessFactors pages describe a job), or None."""
    m = re.search(rf"""(?is)<(\w+)[^>]*itemprop=["']?{prop}["']?[^>]*>""", page)
    if not m:
        return None
    if m[1].lower() == "meta":
        return (re.search(r"""(?i)content=["']([^"']*)""", m[0]) or [None, None])[1]
    depth = 1
    for x in re.finditer(rf"(?i)<(/?){m[1]}\b[^>]*>", page[m.end() :]):
        depth += -1 if x[1] else 1
        if not depth:
            return page[m.end() : m.end() + x.start()]
    return None


def day_of(v):
    """A date from a page as YYYY-MM-DD, or None. SuccessFactors writes "Mon Dec 01 00:00:00 UTC 2026"."""
    v = str(v or "").strip()
    if m := re.match(r"\d{4}-\d{2}-\d{2}", v):
        return m[0]
    try:
        return datetime.strptime(re.sub(r" [A-Z]{2,5} (\d{4})$", r" \1", v), "%a %b %d %H:%M:%S %Y").date().isoformat()
    except ValueError:
        return None


def dates(r, posted, until=None):
    """Keep the date the page gives when the list had none. Raises for an ad that has ended or is very old."""
    posted, until, today = day_of(posted), day_of(until), date.today()
    if until and until < (today - timedelta(days=1)).isoformat():
        raise ValueError("no longer open")
    if not r.get("posted_at") and posted:
        if posted < (today - timedelta(days=OLD_DAYS)).isoformat():
            raise ValueError("an old ad")
        r["posted_at"] = posted


def read_ad(r):
    """The ad's full text from its own page, and in r["office"] the street address it gives, if any.
    Some systems keep the text out of the page but answer with JSON."""
    url, ats = r["url"], r["ats"]
    if ats == "greenhouse" and (m := re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)/jobs/(\d+)", url)):
        host = "boards-api.eu.greenhouse.io" if ".eu.greenhouse" in url else "boards-api.greenhouse.io"
        return json.loads(get(f"https://{host}/v1/boards/{m[1]}/jobs/{m[2]}", "application/json")[0]).get("content")
    if ats == "smartrecruiters" and (m := re.search(r"smartrecruiters\.com/([^/?]+)/(\d+)", url)):
        d = json.loads(get(f"https://api.smartrecruiters.com/v1/companies/{m[1]}/postings/{m[2]}", "application/json")[0])
        l = d.get("location") or {}
        r["office"] = clean_office(
            {"street": l.get("address"), "city": l.get("city"), "postcode": l.get("postalCode"), "lat": l.get("latitude"), "lon": l.get("longitude")}
        )
        parts = ((d.get("jobAd") or {}).get("sections") or {}).values()
        return "\n".join(f"<h3>{p.get('title') or ''}</h3>{p.get('text') or ''}" for p in parts if isinstance(p, dict))
    if ats == "bamboohr" and (m := re.match(r"https://([\w-]+)\.bamboohr\.com/careers/(\d+)", url)):
        d = json.loads(get(f"https://{m[1]}.bamboohr.com/careers/{m[2]}/detail", "application/json")[0])["result"]["jobOpening"]
        dates(r, d.get("datePosted"))
        return d.get("description")
    if ats == "rippling" and (m := re.match(r"https://ats\.rippling\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)/jobs/([\w-]+)", url)):
        d = json.loads(get(f"https://api.rippling.com/platform/api/ats/v1/board/{m[1]}/jobs/{m[2]}", "application/json")[0])
        dates(r, d.get("createdOn"))
        text = d.get("description")
        return "\n".join(str(x) for x in text.values() if x) if isinstance(text, dict) else text
    if ats == "oracle" and (m := re.match(r"https://([^/]+)/hcmUI/CandidateExperience/[\w-]+/sites/([\w-]+)/job/([\w-]+)", url)):
        d = json.loads(
            get(
                f"https://{m[1]}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true"
                f"&finder=ById;Id=%22{m[3]}%22,siteNumber={m[2]}",
                "application/json",
            )[0]
        )["items"][0]
        dates(r, d.get("ExternalPostedStartDate"), d.get("ExternalPostedEndDate"))
        return "\n".join(d.get(k) or "" for k in ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr"))
    page, final = get(url)
    if ats == "workable" and (m := re.search(r"workable\.com/([^/]+)/j/(\w+)", final)):
        d = json.loads(get(f"https://apply.workable.com/api/v2/accounts/{m[1]}/jobs/{m[2]}", "application/json")[0])
        return "\n".join(d.get(k) or "" for k in ("description", "requirements", "benefits"))
    data = posting_data(page)
    if not data and ats == "successfactors":
        dates(r, micro(page, "datePosted"))
        return micro(page, "description")
    dates(r, (data or {}).get("datePosted"), (data or {}).get("validThrough"))
    r["office"] = office_of(data or {}, r.get("location") or "")
    return posting(page)


def platform(url):
    """The hiring system behind an address: its many employers share one server and one speed limit."""
    return ".".join((urlparse(url).hostname or "").split(".")[-2:])


def read_all(rows, deadline):
    """{url: text}. Many systems at once, a few pages at a time from each, and none more from one that says to slow down."""
    out, failed, busy = {}, defaultdict(int), set()

    def one(r):
        p = platform(r["url"])
        if time.time() < deadline and p not in busy:
            try:
                out[r["url"]] = read_ad(r)
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    busy.add(p)
            except Exception:  # noqa: BLE001  closed, moved or slow: leave the job out
                pass
        if not out.get(r["url"]):
            failed[r["ats"]] += 1

    def lane(p):  # one worker per allowed connection, so a slow system never holds up the others
        while True:
            with lock:
                if not waiting[p]:
                    return
                r = waiting[p].pop(0)
            one(r)

    lock, waiting = threading.Lock(), defaultdict(list)
    for r in rows:
        waiting[platform(r["url"])].append(r)
    lanes = [p for p, rs in waiting.items() for _ in range(min(len(rs), 2 if p == "myworkdayjobs.com" else 6))]
    with ThreadPoolExecutor(max_workers=min(40, max(1, len(lanes)))) as pool:
        list(pool.map(lane, lanes))
    return out, dict(failed)


def choose(rows, n_places, first=MAX_JOBS):
    """The order to read them in: the closest titles and newest first, the same share for each place (space a place doesn't use
    goes to the others), and in the first `first` only a few per company and per slow system. The rest follow after."""
    per, seen, queues, ats, later = defaultdict(int), set(), defaultdict(list), defaultdict(int), []
    # undated ones count as a month old: they may be new, but nobody says so
    month = (date.today() - timedelta(days=30)).isoformat()
    for r in sorted(sorted(rows, key=lambda r: str(r["posted_at"] or month), reverse=True), key=lambda r: r.get("tier") or 0):
        co = plain(r["company"]).strip()
        key = (plain(r["title"]).strip(), co)
        if not all(key) or key in seen:
            continue
        seen.add(key)
        if r.get("far") or per[co] >= PER_COMPANY or ats[r["ats"]] >= MOST.get(r["ats"], first):
            later.append(r)
            continue
        per[co] += 1
        ats[r["ats"]] += 1
        queues[r["place"]].append(r)
    out, at = [], [0] * n_places
    while any(at[i] < len(queues[i]) for i in range(n_places)):
        for i in range(n_places):
            if at[i] < len(queues[i]):
                out.append(queues[i][at[i]])
                at[i] += 1
    return out[:first] + sorted(out[first:] + later, key=lambda r: r.get("tier") or 0)


def salary_text(r):
    lo, hi, cur = r["salary_min"], r["salary_max"], r["salary_currency"]
    if not lo or not cur:
        return None
    if not r["salary_period"] and lo < 5000:
        return None  # could be an hour or a month: better not to guess
    unit = {"month": "per month", "monthly": "per month", "hour": "per hour", "hourly": "per hour"}.get((r["salary_period"] or "").lower(), "per year")
    return f"{lo:,.0f} {cur} - {hi or lo:,.0f} {cur} {unit}"


def fetch(P):
    """{jobs, matched, listed, waiting, seconds, errors}: open jobs that fit this person's roles and places. Never raises."""
    try:
        return _fetch(P)
    except Exception as e:  # noqa: BLE001  an extra source must not stop the search
        return nothing(f"hiring systems: {type(e).__name__}")


def nothing(error):
    return {"jobs": [], "matched": 0, "listed": 0, "waiting": [], "unread": {}, "seconds": 0, "errors": [error]}


def split(order, n):
    """(the first n to read now, the rest). An ad whose text is too far to fetch this time always waits."""
    now = [r for r in order if not r.get("far")][:n]
    taken = {r["url"] for r in now}
    return now, [r for r in order if r["url"] not in taken]


def _fetch(P):
    start = time.time()
    where = places(P)
    if not where:
        return nothing("none of the places could be looked up")
    errors = job_list.refresh(start + LISTS)
    files = job_list.files()
    if not files:
        return {**nothing("the list of open jobs couldn't be downloaded"), "errors": errors or ["no lists"]}
    rows = titles(P, where, files)
    if len(rows) < FEW and (more := around(where)):
        known = {r["url"] for r in rows}
        rows += [{**r, "place": r["place"] + len(where)} for r in titles(P, more, files) if r["url"] not in known]
        where += more
    for r in rows:
        w = where[r["place"]]
        r |= {"region": w["label"], "bucket": w["bucket"], "wider": w["wider"]}
    matched = len(rows)
    rows, lost = list_text.plan(rows)
    now, wait = split(choose(rows, len(where)), MAX_JOBS)
    jobs, failed = read_jobs(now)
    return {
        "jobs": jobs,
        "matched": matched,
        "listed": listed(files),
        "waiting": wait[:WAITING],
        "unread": failed,
        "seconds": round(time.time() - start, 1),
        "errors": errors + lost,
    }


def read_jobs(chosen):
    """(jobs in the form of data/raw.json, {system: ads that couldn't be read})."""
    until = time.time() + SECONDS
    listed_text = [r for r in chosen if r["ats"] in list_text.SOURCES]
    with ThreadPoolExecutor(max_workers=1) as side:  # beside the pages, not after them
        texts = side.submit(list_text.texts, listed_text, until)
        body, failed = read_all([r for r in chosen if r["ats"] not in list_text.SOURCES], until)
        body = {**body, **texts.result()}
    for r in listed_text:
        if r["url"] not in body:
            failed[r["ats"]] = failed.get(r["ats"], 0) + 1
    jobs = []
    for r in chosen:
        if len(text := text_of(body.get(r["url"]))) < 200:
            continue
        jobs.append(
            {
                "job_id": "o" + hashlib.sha1(r["url"].encode(), usedforsecurity=False).hexdigest()[:12],
                "source": "open",
                "ats": r["ats"],
                "url": r["url"],
                "title": html.unescape(r["title"]).strip(),
                "company": html.unescape(r["company"]).strip(),
                "location": (r["location"] or "") + (" (remote)" if r["is_remote"] else ""),
                "region": r["region"],
                "bucket": r["bucket"],
                "wider": r["wider"],
                "posted_on": str(r["posted_at"] or "")[:10],
                "salary": salary_text(r),
                "employment_type": r["employment_type"],
                "seniority": None,
                "industries": None,
                "description": text[:12000],
                "queries": [],
                "country": r["country_iso"],
                "office": r.get("office"),
            }
        )
    return jobs, failed


def add_new(raw, jobs):
    """Append the jobs raw doesn't have yet, by title and company. Returns how many."""
    have = {(plain(j.get("title")).strip(), plain(j.get("company")).strip()) for j in raw["jobs"]}
    new = [j for j in jobs if (plain(j["title"]).strip(), plain(j["company"]).strip()) not in have]
    raw["jobs"] += new
    return len(new)


def add_open_jobs(pdir, found):
    """Add them to data/raw.json, leaving out jobs another source already gave."""
    from .steps import load, save

    raw = load(pdir / "data" / "raw.json")
    raw["jobs"] = [j for j in raw["jobs"] if j.get("source") != "open"]
    added = add_new(raw, found["jobs"])
    raw["open"] = {"added": added, **{k: found.get(k) for k in ("matched", "listed", "unread", "seconds", "errors")}}
    save(pdir / "data" / "raw.json", raw)
    save(pdir / "data" / "waiting.json", found.get("waiting") or [])
    print(f"  {added} jobs added from employers' hiring systems ({found['matched']} matched, {found['seconds']} s)")
    for e in found["errors"]:
        print(f"  ! {e}; continuing with the rest")


def read_more(pdir):
    """Read the next matches of the last search and add them. Returns how many were added."""
    from .steps import load, save

    waiting, raw = load(pdir / "data" / "waiting.json", []), load(pdir / "data" / "raw.json")
    if not waiting or not raw:
        return 0
    places_n = 1 + max(r["place"] for r in waiting)
    waiting, lost = list_text.plan(waiting)
    now, wait = split(choose(waiting, places_n, NEXT_JOBS), NEXT_JOBS)
    jobs, failed = read_jobs(now)
    added = add_new(raw, jobs)
    save(pdir / "data" / "raw.json", raw)
    save(pdir / "data" / "waiting.json", wait)
    print(f"  {added} more jobs read, {sum(failed.values())} couldn't be, {len(wait)} left")
    for e in lost:
        print(f"  ! {e}")
    return added
