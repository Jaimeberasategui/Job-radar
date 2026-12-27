"""After build.py: put every company on the map and attach logos and agent stats.

  python -I enrich_site.py --person <slug>

- Where each job is: engine/places.py. The employer's own address from its ad, Spain's official address service for
  Spanish streets (answers kept in shared/addresses.json), or the city. Nothing comes from Google.
- Logo: the icon on the company's own website, saved once to shared/assets/logos/<slug>.png (site.py copies it into the site).
- Adds to site/jobs.json: job.geo {lat, lon, address, precise, src, country, region, muni}, job.logo, "agent" (pipeline
  counters) and, only with RADAR_CONTACTS=1, "outreach" and "people".
"""

import json
import re
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import places  # noqa: E402
import requirements  # noqa: E402
import switches  # noqa: E402
from common import ASSETS, DATA, SHARED, SITE  # noqa: E402

ICON_SECONDS = 25  # stop fetching logos after this long; the rest show initials and are tried again next time
IMAGE = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"\x00\x00\x01\x00", b"RIFF")


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", norm(s)).strip("-")[:40] or "x"


def load(name, default):
    p = (SHARED if name in ("addresses.json", "growth.json", "companies.json") else DATA) / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def icon(dom):
    """The company's own website icon, or None."""
    import urllib.request

    from radar.open_jobs import OPENER, public

    for path in ("apple-touch-icon.png", "favicon.ico"):
        try:
            req = urllib.request.Request(public(f"https://{dom}/{path}"), headers={"User-Agent": "Mozilla/5.0 (compatible; job-radar)"})
            with OPENER.open(req, timeout=6) as r:
                b = r.read(400_000)
            if len(b) > 120 and b.startswith(IMAGE):
                return b
        except Exception:  # noqa: BLE001  no icon there: try the next, then show initials
            continue
    return None


def look_up(wanted, known):
    """Spanish street addresses that aren't known yet, three at a time. A failed request is not remembered, so it is tried again."""

    def one(office):
        try:
            return places.key_of(office), places.carto(office)
        except Exception:  # noqa: BLE001
            return None

    new = {places.key_of(o): o for o in wanted if places.key_of(o) not in known}
    with ThreadPoolExecutor(max_workers=3) as pool:
        known.update(dict(r for r in pool.map(one, new.values()) if r))
    return len(new)


def main():
    site = json.loads((SITE / "jobs.json").read_text(encoding="utf-8"))
    known = load("addresses.json", {})
    growth = load("growth.json", {})
    companies = load("companies.json", {})
    outreach = load("outreach.json", []) if switches.contacts() else []
    raw = {requirements.job_key(j): j for j in load("raw.json", {"jobs": []})["jobs"]}
    jobs = site["jobs"]
    have = {j["company"] for j in jobs}
    jobs.extend(
        {
            "id": "o-" + slug(o["company"]),
            "company": o["company"],
            "title": o["job_title"],
            "location": o.get("location", ""),
            "url": o.get("job_url", ""),
            "bucket": o.get("bucket", "spain"),
            "category": "Found by Firecrawl",
            "source": "firecrawl",
        }
        for o in outreach
        if o["company"] not in have
    )

    def facts(j):
        r = raw.get(str(j["id"])) or {}
        return j.get("location") or "", r.get("country"), r.get("office")

    asked = look_up([o for loc, cc, o in map(facts, jobs) if places.needs_lookup(o, loc, cc)], known)
    if asked:
        (SHARED / "addresses.json").write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")

    def domain_of(j):
        dom = (growth.get(j["company"]) or {}).get("domain") or (companies.get(j["company"]) or {}).get("domain") or ""
        return dom if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", dom) and not re.search(r"(google|linkedin|facebook|instagram|wix|business\.site)\.", dom) else ""

    logos = {}
    for j in jobs:
        lp, dom = ASSETS / "logos" / f"{slug(j['company'])}.png", domain_of(j)
        none = lp.with_suffix(".none")  # no icon there last time: ask again after two months
        if dom and not lp.exists() and not (none.exists() and time.time() - none.stat().st_mtime < 60 * 86400):
            logos.setdefault(lp, dom)
    (ASSETS / "logos").mkdir(exist_ok=True)
    pool, stop = ThreadPoolExecutor(max_workers=12), time.time() + ICON_SECONDS
    todo = {pool.submit(lambda d: icon(d) or b"" if time.time() < stop else None, d): lp for lp, d in logos.items()}
    for f in as_completed(todo):
        if f.result():
            todo[f].write_bytes(f.result())
        elif f.result() == b"":
            todo[f].with_suffix(".none").touch()
    pool.shutdown()

    for j in jobs:
        loc, cc, office = facts(j)
        j["geo"] = places.locate(loc, cc, office, known)
        dom = domain_of(j)
        if dom:
            lp = ASSETS / "logos" / f"{slug(j['company'])}.png"
            if lp.exists():
                j["logo"] = f"logos/{lp.name}"
            j["domain"] = dom
    site["geo_v"] = places.VERSION
    top = site.get("top15", [])
    contacts = [c for o in outreach for c in o.get("contacts", [])]
    site["contacts"] = switches.contacts()
    people = load("people.json", {}) if site["contacts"] else {}
    site["outreach"] = outreach
    site["people"] = {t["id"]: people[t["id"]] for t in top if t["id"] in people}  # radar/people.py
    site["agent"] = {
        "scanned": site.get("scanned", 0),
        "kept": sum(1 for j in jobs if j.get("source") != "firecrawl"),
        "companies": len({j["company"] for j in jobs}),
        "growing": sum(1 for g in growth.values() if (g.get("growth_12m_pct") or 0) > 0),
        "researched": len(growth),
        "top15": len(top),
        "tailored": sum(1 for t in top if t.get("cv")),
        "contacts": len(contacts),
        "verified": sum(1 for c in contacts if c.get("email_verified")),
        "drafts": sum(1 for c in contacts if c.get("draft_body")),
        "located": sum(1 for j in jobs if (j.get("geo") or {}).get("precise")),
        "treg_usd": round(site.get("cost_usd") or 0, 4),
    }
    (SITE / "jobs.json").write_text(json.dumps(site, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"On the map: {site['agent']['located']} jobs at their street address, {sum(1 for j in jobs if 'lat' in (j['geo'] or {}))} in all "
        f"(of {len(jobs)}); logos {sum(1 for j in jobs if j.get('logo'))}"
    )


if __name__ == "__main__":
    main()
