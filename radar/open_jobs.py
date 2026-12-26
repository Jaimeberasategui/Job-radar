"""The main job source, free: a public, daily copy of the jobs on employers' own hiring systems (Greenhouse, Lever, Ashby,
Workday, SmartRecruiters, ...). Dataset by Stapply, CC0: https://github.com/kalil0321/ats-scrapers

Finding: DuckDB reads only the title, place and date columns of the hosted files, so the person's searches are never sent
anywhere. Reading: the ad text comes from each chosen job's own public page, because the text columns are over a gigabyte;
a page that is gone means the job is closed, so it is left out.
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
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
from places import ALSO, COUNTRY, EU, clean_office, office_of  # noqa: E402

BASE = "https://storage.stapply.ai/jobs/v1/{}/jobs.parquet"
SOURCES = ["greenhouse", "lever", "ashby", "smartrecruiters", "personio", "teamtailor", "recruitee", "workable",
           "phenom", "eightfold", "softgarden", "join_com", "jazzhr", "talentbrew", "career_site",
           "workday"]  # last: the biggest list, and the fewest of its ads can be read
MAX_AGE_DAYS = 30   # employers' pages stay open for weeks
MAX_JOBS = 800      # texts read per run, shared between the person's places
MOST = {"workday": 40}  # it soon answers "too many requests"; what it allows is respected
PER_COMPANY = 4
LISTS = 60          # seconds for the lists of jobs (about 30 on a normal connection); a list that isn't in by then is left out
SECONDS = 60        # then seconds for the ads themselves, never eaten up by slow lists; what arrived is kept

LEVEL_WORDS = {"junior", "graduate", "entry", "level", "trainee", "associate", "intern", "internship", "early", "career",
               "startup", "startups", "remote", "senior", "becario", "praktikum", "stage", "stagiaire",
               "the", "and", "of", "to", "in", "for", "de", "del", "la", "el", "en", "y", "et", "und", "du", "des", "le", "e", "di", "da", "do"}
SENIOR = r"\b(senior|snr|sr|lead|head|director|principal|staff|vp|vice president|manager|president)\b"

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


def places(P):
    """[{label, cities, countries, remote, phrases}] for each of the person's places."""
    out = []
    for l in P["locations"]:
        parts = [plain(x).strip() for x in l["linkedin"].split(",")]
        code = (l.get("country") or COUNTRY.get(parts[-1]) or "").upper()
        remote = l.get("bucket") == "remote"
        if "european union" in parts[0] or code == "EU" or parts[0] in ("europe", "european economic area"):
            countries = EU
        else:
            countries = [code] if code else []
        whole_country = parts[0] in COUNTRY or countries == EU
        cities = [] if whole_country else sorted(next((set(a) for a in ALSO if parts[0] in a), {parts[0]}))
        if whole_country and not countries:
            continue
        out.append({"label": l["label"], "cities": cities, "countries": countries, "remote": remote,
                    "phrases": phrases(P["queries_" + l.get("queries", "core")])})
    return out


def lit(s):
    return "'" + s.replace("'", "''") + "'"


def word_rx(words):
    return r"\b(" + "|".join(re.escape(w) for w in words) + r")\b"


def title_sql(ph):
    # re.escape on plain words is safe in DuckDB's RE2; \b keeps "ops" out of "shops"
    return "(" + " OR ".join("(" + " AND ".join(f"regexp_matches(t, {lit(word_rx([w]))})" for w in sorted(p)) + ")" for p in ph) + ")"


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


def connect():
    import duckdb
    c = duckdb.connect()
    c.execute("INSTALL httpfs; LOAD httpfs; SET threads=2")
    return c


def titles(source, where, senior_ok, since, deadline):
    c = connect()
    t = threading.Timer(max(1, deadline - time.time()), c.interrupt)
    t.start()
    try:
        labels = " ".join(f"WHEN {place_sql(p)} AND {title_sql(p['phrases'])} THEN {i}" for i, p in enumerate(where))
        sql = f"""SELECT * FROM (SELECT *, CASE {labels} END AS place FROM (
            SELECT url, title, company, location, country_iso, is_remote, posted_at, salary_min, salary_max, salary_currency,
                   salary_period, employment_type, strip_accents(lower(title)) AS t, strip_accents(lower(coalesce(location, ''))) AS l
            FROM '{BASE.format(source)}' WHERE posted_at >= {lit(since)}))
          WHERE place IS NOT NULL {'' if senior_ok else f'AND NOT regexp_matches(t, {lit(SENIOR)})'}"""
        cur = c.execute(sql)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r), ats=source) for r in cur.fetchall()]
    finally:
        t.cancel()
        c.close()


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


def read_ad(r):
    """The ad's full text from its own page, and in r["office"] the street address it gives, if any.
    Three systems keep the text out of the page but answer with JSON."""
    url, ats = r["url"], r["ats"]
    if ats == "greenhouse" and (m := re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)/jobs/(\d+)", url)):
        host = "boards-api.eu.greenhouse.io" if ".eu.greenhouse" in url else "boards-api.greenhouse.io"
        return json.loads(get(f"https://{host}/v1/boards/{m[1]}/jobs/{m[2]}", "application/json")[0]).get("content")
    if ats == "smartrecruiters" and (m := re.search(r"smartrecruiters\.com/([^/?]+)/(\d+)", url)):
        d = json.loads(get(f"https://api.smartrecruiters.com/v1/companies/{m[1]}/postings/{m[2]}", "application/json")[0])
        l = d.get("location") or {}
        r["office"] = clean_office({"street": l.get("address"), "city": l.get("city"), "postcode": l.get("postalCode"),
                                    "lat": l.get("latitude"), "lon": l.get("longitude")})
        parts = ((d.get("jobAd") or {}).get("sections") or {}).values()
        return "\n".join(f"<h3>{p.get('title') or ''}</h3>{p.get('text') or ''}" for p in parts if isinstance(p, dict))
    page, final = get(url)
    if ats == "workable" and (m := re.search(r"workable\.com/([^/]+)/j/(\w+)", final)):
        d = json.loads(get(f"https://apply.workable.com/api/v2/accounts/{m[1]}/jobs/{m[2]}", "application/json")[0])
        return "\n".join(d.get(k) or "" for k in ("description", "requirements", "benefits"))
    r["office"] = office_of(posting_data(page) or {}, r.get("location") or "")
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


def choose(rows, n_places):
    """Newest first, a few per company, the same share for each place; space a place doesn't use goes to the others."""
    per, seen, queues, ats = defaultdict(int), set(), defaultdict(list), defaultdict(int)
    for r in sorted(rows, key=lambda r: str(r["posted_at"]), reverse=True):
        co = plain(r["company"]).strip()
        key = (plain(r["title"]).strip(), co)
        if not all(key) or key in seen or per[co] >= PER_COMPANY or ats[r["ats"]] >= MOST.get(r["ats"], MAX_JOBS):
            continue
        seen.add(key)
        per[co] += 1
        ats[r["ats"]] += 1
        queues[r["place"]].append(r)
    out = []
    while len(out) < MAX_JOBS and any(queues.values()):
        for i in range(n_places):
            if queues[i] and len(out) < MAX_JOBS:
                out.append(queues[i].pop(0))
    return out


def salary_text(r):
    lo, hi, cur = r["salary_min"], r["salary_max"], r["salary_currency"]
    if not lo or not cur:
        return None
    if not r["salary_period"] and lo < 5000:
        return None  # could be an hour or a month: better not to guess
    unit = {"month": "per month", "monthly": "per month", "hour": "per hour", "hourly": "per hour"}.get((r["salary_period"] or "").lower(), "per year")
    return f"{lo:,.0f} {cur} - {hi or lo:,.0f} {cur} {unit}"


def each(sources, fn, errors):
    """fn(source) for every source at once; a source that fails is noted and left out."""
    def one(s):
        try:
            return s, fn(s)
        except Exception as e:  # noqa: BLE001  one broken file must not lose the others
            errors.append(f"{s}: {type(e).__name__}")
            return s, None
    with ThreadPoolExecutor(max_workers=4) as pool:  # more at once is no faster and makes a weak connection fail
        return [(s, r) for s, r in pool.map(one, sources) if r]


def fetch(P):
    """{jobs, matched, seconds, errors}: open jobs that fit this person's searches and places. Never raises."""
    try:
        return _fetch(P)
    except Exception as e:  # noqa: BLE001  an extra source must not stop the search
        return {"jobs": [], "matched": 0, "unread": {}, "seconds": 0, "errors": [f"hiring systems: {type(e).__name__}"]}


def titles_again(source, *rest):
    """titles(), with a second try if the connection dropped and there is still time."""
    try:
        return titles(source, *rest)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "InterruptException" or rest[-1] - time.time() < 5:
            raise
        time.sleep(1)
        return titles(source, *rest)


def _fetch(P):
    start, errors = time.time(), []
    lists_by = start + LISTS
    where = places(P)
    if not where:
        return {"jobs": [], "matched": 0, "unread": {}, "seconds": 0, "errors": ["none of the places could be looked up"]}
    since = (date.today() - timedelta(days=MAX_AGE_DAYS)).isoformat()
    senior_ok = (P.get("years_experience") or 0) > 3
    rows = [r for _, rs in each(SOURCES, lambda s: titles_again(s, where, senior_ok, since, lists_by), errors) for r in rs]
    chosen = choose(rows, len(where))
    body, failed = read_all(chosen, time.time() + SECONDS)
    jobs = []
    for r in chosen:
        if len(text := text_of(body.get(r["url"]))) < 200:
            continue
        jobs.append({"job_id": "o" + hashlib.sha1(r["url"].encode()).hexdigest()[:12], "source": "open", "ats": r["ats"], "url": r["url"],
                     "title": html.unescape(r["title"]).strip(), "company": html.unescape(r["company"]).strip(),
                     "location": (r["location"] or "") + (" (remote)" if r["is_remote"] else ""), "region": where[r["place"]]["label"],
                     "posted_on": str(r["posted_at"])[:10], "salary": salary_text(r), "employment_type": r["employment_type"],
                     "seniority": None, "industries": None, "description": text[:12000], "queries": [],
                     "country": r["country_iso"], "office": r.get("office")})
    return {"jobs": jobs, "matched": len(rows), "unread": failed, "seconds": round(time.time() - start, 1), "errors": errors}


def add_open_jobs(pdir, found):
    """Add them to data/raw.json, leaving out jobs another source already gave."""
    from .steps import load, save
    raw = load(pdir / "data" / "raw.json")
    raw["jobs"] = [j for j in raw["jobs"] if j.get("source") != "open"]
    have = {(plain(j.get("title")).strip(), plain(j.get("company")).strip()) for j in raw["jobs"]}
    new = [j for j in found["jobs"] if (plain(j["title"]).strip(), plain(j["company"]).strip()) not in have]
    raw["jobs"] += new
    raw["open"] = {"matched": found["matched"], "added": len(new), "unread": found["unread"], "seconds": found["seconds"], "errors": found["errors"]}
    save(pdir / "data" / "raw.json", raw)
    print(f"  {len(new)} jobs added from employers' hiring systems ({found['matched']} matched, {found['seconds']} s)")
    for e in found["errors"]:
        print(f"  ! {e} skipped; continuing with the rest")
