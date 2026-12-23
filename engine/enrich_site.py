"""After build.py: put every company on the map and attach contacts, logos and agent stats.

  python -I enrich_site.py --person <slug>

- Office location: Google Places via treg serper.google.serp.places ($0.001 per new company, cached
  60 days in data/offices.json). Accepted only when the place name matches the company.
  Fallback: municipality from the posting (data/munis.json) or a city table.
- Logo: favicon of the company domain, saved once to shared/assets/logos/<slug>.png (site.py copies it into the site).
- Adds to site/jobs.json: job.geo {lat, lon, region, place, address, precise}, job.logo,
  "outreach" (data/outreach.json) and "agent" (pipeline counters for the dashboard).
"""
import json
import re
import subprocess
import sys
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import costs  # noqa: E402
from common import ASSETS, DATA, SHARED, SITE, treg_bin  # noqa: E402

TREG = Path(treg_bin())
CITIES = {  # lat, lon for non-Spanish postings
    "london": (51.5072, -0.1276), "harrow": (51.58, -0.334), "hammersmith": (51.492, -0.223),
    "cambridge": (52.2053, 0.1218), "milton keynes": (52.04, -0.759), "berlin": (52.52, 13.405),
    "munich": (48.137, 11.575), "hamburg": (53.551, 9.993), "amsterdam": (52.3676, 4.9041),
    "rotterdam": (51.9244, 4.4777), "paris": (48.8566, 2.3522), "lisboa": (38.7223, -9.1393),
    "lisbon": (38.7223, -9.1393), "porto": (41.1579, -8.6291), "copenhagen": (55.6761, 12.5683),
    "dublin": (53.3498, -6.2603), "stockholm": (59.3293, 18.0686), "zurich": (47.3769, 8.5417),
    "milan": (45.4642, 9.19), "brussels": (50.8503, 4.3517), "warsaw": (52.2297, 21.0122),
    "vienna": (48.2082, 16.3738), "prague": (50.0755, 14.4378), "malta": (35.9375, 14.3754),
    "portugal": (39.5, -8.0), "poland": (52.0, 19.0), "italy": (42.8, 12.5), "germany": (51.0, 10.0),
    "france": (46.6, 2.4), "netherlands": (52.2, 5.3), "united kingdom": (52.5, -1.5), "ireland": (53.3, -7.7),
}


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", norm(s)).strip("-")[:40] or "x"


def load(name, default):
    p = (SHARED if name in ("offices.json", "munis.json", "growth.json", "companies.json") else DATA) / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def places(q):
    r = subprocess.run([str(TREG), "--json", "call", "serper.google.serp.places", "--method", "POST",
                        "--data", json.dumps({"q": q, "gl": "es"})], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    try:
        return json.loads(r.stdout)["result"].get("places", [])
    except Exception:
        return []


def matches(company, title):
    a, b = norm(company), norm(title)
    a = re.sub(r"\b(sl|sa|ltd|gmbh|inc|group|spain|espana|technologies|labs)\b", "", a).strip()
    return bool(a) and (a in b or b.split(" ")[0] == a.split(" ")[0] and len(a.split(" ")[0]) > 3)


def city_of(loc):
    return (loc or "").split(",")[0].replace(" Area", "").replace("Greater ", "").replace(" Metropolitan", "").strip()


def in_spain(loc):
    return "spain" in norm(loc) or "madrid" in norm(loc)


def main():
    site = json.loads((SITE / "jobs.json").read_text(encoding="utf-8"))
    offices = load("offices.json", {})
    munis = load("munis.json", {})
    growth = load("growth.json", {})
    companies = load("companies.json", {})
    outreach = load("outreach.json", [])
    byname = {}
    for code, m in munis.items():
        byname.setdefault(norm(m["name"]), m)
    pts = list(munis.values())

    def region_at(lat, lon):
        best = min(pts, key=lambda m: (m["lat"] - lat) ** 2 + ((m["lon"] - lon) * 0.78) ** 2)
        return best["region"], best["name"]

    def near_es(lat, lon):
        return min((m["lat"] - lat) ** 2 + (m["lon"] - lon) ** 2 for m in pts) < 0.05

    stale = (date.today() - timedelta(days=60)).isoformat()
    spent = 0
    jobs = site["jobs"]
    extra = [{"id": "o-" + slug(o["company"]), "company": o["company"], "title": o["job_title"],
              "location": o.get("location", ""), "url": o.get("job_url", ""),
              "bucket": o.get("bucket", "spain"), "category": "Found by Firecrawl", "source": "firecrawl"}
             for o in outreach if o["company"] not in {j["company"] for j in jobs}]
    jobs.extend(extra)
    office_key = lambda co, loc: norm(co) + "|" + norm(city_of(loc) or loc)  # noqa: E731

    def office(want):
        co, loc = want
        city = city_of(loc)
        q = f"{co} oficinas {'España' if norm(city) in ('spain', '') else city}"
        hit = next((p for p in places(q) if "latitude" in p and matches(co, p.get("title", ""))), None)
        return {"checked": date.today().isoformat(), **({"lat": hit["latitude"], "lon": hit["longitude"],
                "address": hit.get("address", ""), "website": hit.get("website", ""),
                "place": hit.get("title", "")} if hit else {"miss": True})}

    want = {}
    for j in jobs:
        key = office_key(j["company"], j.get("location", ""))
        if TREG.exists() and (key not in offices or offices[key].get("checked", "") < stale):
            want.setdefault(key, (j["company"], j.get("location", "")))
    with ThreadPoolExecutor(max_workers=6) as pool:
        offices.update(zip(want, pool.map(office, want.values())))
    spent += 0.001 * len(want)

    def domain_of(j):
        o = offices.get(office_key(j["company"], j.get("location", "")), {})
        dom = (growth.get(j["company"]) or {}).get("domain") or (companies.get(j["company"]) or {}).get("domain") or re.sub(r"^https?://(www\.)?([^/?]+).*$", r"\2", o.get("website", "") or "")
        return "" if re.search(r"(google|linkedin|facebook|instagram|wix|business\.site)\.", dom or "") else dom or ""

    def logo(item):
        lp, dom = item
        try:
            with urllib.request.urlopen(f"https://www.google.com/s2/favicons?domain={dom}&sz=64", timeout=15) as r:
                b = r.read()
            if len(b) > 120:
                lp.write_bytes(b)
        except Exception:
            pass

    logos = {}
    for j in jobs:
        lp, dom = ASSETS / "logos" / f"{slug(j['company'])}.png", domain_of(j)
        if dom and not lp.exists():
            logos.setdefault(lp, dom)
    (ASSETS / "logos").mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(logo, logos.items()))

    for j in jobs:
        co, loc = j["company"], j.get("location", "")
        key = office_key(co, loc)
        o = offices.get(key, {})
        parts = [norm(p) for p in loc.split(",")]
        exp = None  # where the posting says the job is
        m = next((byname[p] for p in parts if p in byname), None) if in_spain(loc) else None
        if m:
            exp = {"lat": m["lat"], "lon": m["lon"], "address": m["name"]}
        else:
            c = next((CITIES[p] for p in parts if p in CITIES), None) or \
                next((CITIES[w] for p in parts for w in CITIES if w in p), None)
            if c:
                exp = {"lat": c[0], "lon": c[1], "address": city_of(loc)}
        geo = None
        if not o.get("miss") and "lat" in o:
            if exp and norm(city_of(loc)) not in ("spain", "portugal", "poland", "italy", "germany", "france"):
                ok = abs(o["lat"] - exp["lat"]) < 0.6 and abs(o["lon"] - exp["lon"]) < 0.8
            else:
                ok = not in_spain(loc) or near_es(o["lat"], o["lon"])
            if ok:
                geo = {"lat": o["lat"], "lon": o["lon"], "address": o.get("address", ""), "precise": True}
        if not geo and exp:
            geo = {**exp, "precise": False}
        if geo:
            if in_spain(loc) and near_es(geo["lat"], geo["lon"]):
                geo["country"] = "es"
                geo["region"], geo["muni"] = region_at(geo["lat"], geo["lon"])
            else:
                geo["country"] = "eu"
        elif in_spain(loc):
            geo = {"country": "es", "anywhere": True}
        j["geo"] = geo
        dom = domain_of(j)
        if dom:
            lp = ASSETS / "logos" / f"{slug(co)}.png"
            if lp.exists():
                j["logo"] = f"logos/{lp.name}"
            j["domain"] = dom
    (SHARED / "offices.json").write_text(json.dumps(offices, ensure_ascii=False, indent=1), encoding="utf-8")
    top = site.get("top15", [])
    contacts = [c for o in outreach for c in o.get("contacts", [])]
    site["outreach"] = outreach
    known = load("people.json", {})
    site["people"] = {t["id"]: known[t["id"]] for t in top if t["id"] in known}  # radar/people.py
    site["agent"] = {
        "scanned": site.get("scanned", 0), "kept": sum(1 for j in jobs if j.get("source") != "firecrawl"),
        "companies": len({j["company"] for j in jobs}),
        "growing": sum(1 for g in growth.values() if (g.get("growth_12m_pct") or 0) > 0),
        "researched": len(growth), "top15": len(top),
        "tailored": sum(1 for t in top if t.get("cv")),
        "contacts": len(contacts), "verified": sum(1 for c in contacts if c.get("email_verified")),
        "drafts": sum(1 for c in contacts if c.get("draft_body")),
        "located": sum(1 for j in jobs if (j.get("geo") or {}).get("precise")),
        "treg_usd": round((site.get("cost_usd") or 0) + spent, 4),
    }
    (SITE / "jobs.json").write_text(json.dumps(site, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if spent:
        costs.add(DATA, "office locations (treg)", spent)
    print(f"Located {site['agent']['located']}/{len(jobs)} precisely, places cost ${spent:.3f}, "
          f"logos {sum(1 for j in jobs if j.get('logo'))}, contacts {len(contacts)}")


if __name__ == "__main__":
    main()
