"""Where a job is, from open data only. Nothing here comes from Google.

1. The street address the employer wrote in its own job ad (with its coordinates when it gives them).
2. Spanish street addresses without coordinates: CartoCiudad, Spain's official address service (IGN/CNIG, CC BY 4.0).
3. Otherwise the city the ad names: shared/munis.json (Spain) or shared/cities.tsv (GeoNames, CC BY 4.0).
A city is never shown as an exact office: "precise" is only true for 1 and 2.
"""

import json
import re
import unicodedata
import urllib.parse
import urllib.request
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path

SHARED = Path(__file__).resolve().parent.parent / "shared"
VERSION = 2  # raise when places are worked out differently: saved results are then placed again when the app starts
CARTO = "https://www.cartociudad.es/geocoder/api/geocoder/candidates?"
EU = ("AT BE BG HR CY CZ DE DK EE ES FI FR GR HU IE IT LT LU LV MT NL PL PT RO SE SI SK").split()


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").replace("ø", "o").replace("Ø", "O").replace("ł", "l").replace("Ł", "L"))
    return re.sub(r"[^a-z0-9]+", " ", s.encode("ascii", "ignore").decode().lower()).strip()


def _countries():
    """[(code, name, continent, currency)], the most people first."""
    path = SHARED / "countries.tsv"
    return [tuple(l.split("\t")) for l in path.read_text(encoding="utf-8").splitlines() if l and l[0] != "#"] if path.exists() else []


COUNTRIES = _countries()
COUNTRY = {norm(n): c for c, n, *_ in COUNTRIES}
COUNTRY_NAME = {c: n for c, n, *_ in COUNTRIES} | {"NL": "Netherlands"}
CURRENCY = {c: cur for c, _, _, cur in COUNTRIES}
# the same city in the languages employers write it in (accents are ignored when matching)
# EURES gives the area of a job, not its city: the words it uses for the area around each of these cities (no accents).
AREA = {
    "lyon": "rhone auvergne",
    "marseille": "bouches du rhone",
    "toulouse": "haute garonne",
    "bordeaux": "gironde",
    "lille": "nord hauts de france",
    "nantes": "loire atlantique",
    "strasbourg": "bas rhin",
    "montpellier": "herault",
    "nice": "alpes maritimes",
    "rennes": "ille et vilaine",
    "grenoble": "isere",
    "goteborg": "vastra gotalands",
    "gothenburg": "vastra gotalands",
    "malmo": "skane lan",
    "warsaw": "mazowieckie",
    "krakow": "małopolskie",
    "wroclaw": "dolnoslaskie",
    "poznan": "wielkopolskie",
    "katowice": "slaskie",
    "copenhagen": "hovedstaden",
    "brno": "jihomoravsky",
    "tampere": "pirkanmaa",
    "turku": "varsinais suomi",
}
ALSO = [
    ("vienna", "wien"),
    ("munich", "munchen", "muenchen"),
    ("cologne", "koln", "koeln"),
    ("zurich", "zuerich"),
    ("geneva", "geneve", "genf"),
    ("seville", "sevilla"),
    ("lisbon", "lisboa"),
    ("milan", "milano"),
    ("rome", "roma"),
    ("turin", "torino"),
    ("florence", "firenze"),
    ("brussels", "bruxelles", "brussel"),
    ("antwerp", "antwerpen"),
    ("the hague", "den haag"),
    ("copenhagen", "kobenhavn"),
    ("gothenburg", "goteborg"),
    ("prague", "praha"),
    ("warsaw", "warszawa"),
    ("krakow", "cracow"),
    ("athens", "athina"),
    ("bucharest", "bucuresti"),
    ("frankfurt", "frankfurt am main"),
    ("nuremberg", "nurnberg"),
    ("mexico city", "ciudad de mexico"),
    ("a coruna", "la coruna"),
    ("porto", "oporto"),
    ("helsinki", "helsingfors"),
    ("san sebastian", "donostia"),
    ("new york city", "new york", "nyc"),
    ("bengaluru", "bangalore"),
    ("gurugram", "gurgaon"),
    ("kyiv", "kiev"),
    ("ho chi minh city", "saigon"),
    ("palma", "palma de mallorca"),
    ("vitoria gasteiz", "vitoria"),
    ("quebec", "quebec city"),
    ("washington", "washington dc"),
    ("ghent", "gent", "gand"),
    ("bruges", "brugge"),
    ("basel", "basle", "bale"),
    ("naples", "napoli"),
    ("genoa", "genova"),
    ("venice", "venezia"),
    ("hanover", "hannover"),
    ("saragossa", "zaragoza"),
]
COUNTRY |= {"netherlands": "NL", "czech republic": "CZ"}
NAMES = {
    **COUNTRY,
    "espana": "ES",
    "uk": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "usa": "US",
    "deutschland": "DE",
    "italia": "IT",
    "osterreich": "AT",
    "schweiz": "CH",
    "nederland": "NL",
    "polska": "PL",
}


@lru_cache(maxsize=1)
def munis():
    out = {}
    for m in json.loads((SHARED / "munis.json").read_text(encoding="utf-8")).values():
        for name in {m["name"], *m["name"].split("/")}:
            out.setdefault(norm(name), m)
    for group in ALSO:  # "Seville" for Sevilla
        hit = next((out[n] for n in group if n in out), None)
        for n in group if hit else ():
            out.setdefault(n, hit)
    return out


@lru_cache(maxsize=1)
def cities():
    """{name: [(country, lat, lon)]}, the biggest city first."""
    out = {}
    for line in (SHARED / "cities.tsv").read_text(encoding="utf-8").splitlines():
        if line and line[0] != "#":
            name, cc, lat, lon = line.split("\t")[:4]
            out.setdefault(name, []).append((cc, float(lat), float(lon)))
    return out


def parts_of(loc):
    out = []
    for p in re.split(r"[,;|/()]| - | – | or | and ", loc or ""):
        p = re.sub(r"\b(greater|metropolitan|area|region|city of|provincia de|comunidad de)\b", " ", norm(p))
        if p := " ".join(p.split()):
            out.append(p)
    return out


def country_of(loc, code=None):
    return (code or "").upper() or next((NAMES[p] for p in reversed(parts_of(loc)) if p in NAMES), "")


def city(loc, code=None):
    """{lat, lon, address, cc} of the first city the text names, or None. A country alone is not a place to pin."""
    cc = country_of(loc, code)
    for p in parts_of(loc):
        if p in NAMES:
            continue
        if cc in ("ES", "") and p in munis() and (cc or "spain" in norm(loc)):
            m = munis()[p]  # a municipality's middle can be fields: the town itself is better when it is listed
            c = next(({"lat": c[1], "lon": c[2]} for c in cities().get(p, []) if c[0] == "ES"), None)
            return {**(c if c and near(c, m, 40) else {"lat": m["lat"], "lon": m["lon"]}), "address": m["name"], "cc": "ES"}
        hit = next((c for c in cities().get(p, []) if not cc or c[0] == cc), None)
        if hit:
            return {"lat": hit[1], "lon": hit[2], "address": p.title(), "cc": hit[0]}
    return None


def near(a, b, km=60):
    from math import cos, hypot, radians

    return hypot(a["lat"] - b["lat"], (a["lon"] - b["lon"]) * cos(radians(b["lat"]))) * 111 < km


def number(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def office_of(d, wanted=""):
    """The street address in a schema.org JobPosting, or None. With several, only one in the job's own city counts."""
    locs = d.get("jobLocation") if isinstance(d.get("jobLocation"), list) else [d.get("jobLocation")]
    found = []
    for l in locs:
        a = l.get("address") if isinstance(l, dict) else None
        if not isinstance(a, dict):
            continue
        a = {k: v.get("name") if isinstance(v, dict) else v for k, v in a.items()}
        g = l.get("geo") if isinstance(l.get("geo"), dict) else {}
        found.append(
            clean_office(
                {
                    "street": a.get("streetAddress"),
                    "city": a.get("addressLocality"),
                    "postcode": a.get("postalCode"),
                    "lat": g.get("latitude"),
                    "lon": g.get("longitude"),
                }
            )
        )
    found = [f for f in found if f]
    here = [f for f in found if f.get("city") and norm(f["city"]) in norm(wanted)]
    return here[0] if here else found[0] if len(locs) == 1 and found else None


def clean_office(o):
    """Only a street with a house number is an office; "Madrid" or "Hybrid" in the street field is not."""
    street = " ".join(str(o.get("street") or "").split())[:120]
    if not re.search(r"\d", street) or not re.search(r"[^\W\d_]{3}", street) or "http" in street:
        return None
    out = {"street": street, "city": str(o.get("city") or "").strip()[:60], "postcode": str(o.get("postcode") or "").strip()[:12]}
    lat, lon = number(o.get("lat")), number(o.get("lon"))
    if lat and lon and abs(lat) <= 90 and abs(lon) <= 180:
        out |= {"lat": lat, "lon": lon}
    return out


def carto(office, get=None):
    """{lat, lon} of a Spanish street address, or {"miss": True}. Only a hit on that house number in that town counts."""
    street = re.sub(r"^\s*c(?:[./]|\b)\s*/?\s*", "Calle ", office["street"], flags=re.I)  # "C/ Goya 5", "C. Goya, 5"
    street = (re.match(r".*?[^\W\d_]{3}.*?\d+", street) or [street])[0]  # floor and door numbers confuse the search
    q = ", ".join(x for x in (street, office["city"]) if x)
    url = CARTO + urllib.parse.urlencode({"q": q, "limit": 5})
    if get:
        rows = get(url)
    else:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "job-radar"}), timeout=12) as r:
            rows = json.loads(r.read(500_000))
    town, numbers = norm(office["city"]), re.findall(r"\d+", street)
    words = {w for w in norm(street).split() if len(w) > 3 and not w.isdigit()} - {"calle", "avenida", "avinguda", "carrer", "paseo", "plaza"}
    for c in rows if isinstance(rows, list) else []:
        if (
            c.get("type") == "portal"
            and town
            and town in (norm(c.get("muni")), norm(c.get("poblacion")), *(norm(x) for x in (c.get("muni") or "").split("/")))
            and str(c.get("portalNumber")) in numbers
            and words & set(norm(c.get("address")).split())
            and c.get("lat")
            and c.get("lng")
        ):
            return {"lat": round(c["lat"], 6), "lon": round(c["lng"], 6)}
    return {"miss": True}


def key_of(office):
    return norm(f"{office['street']} {office['city']}")


def needs_lookup(office, loc, code=None):
    return bool(office and "lat" not in office and office["city"] and (country_of(loc, code) or "") == "ES")


def locate(loc, code=None, office=None, known=None):
    """The job's pin: {lat, lon, address, precise, src, country, region?, muni?}, {"country": "es", "anywhere": True} or None."""
    town, geo = city(loc, code), None
    if office:
        pt = office if "lat" in office else (known or {}).get(key_of(office)) or {}
        full = ", ".join(x for x in (office["street"], office["city"]) if x)
        if "lat" in pt and (not town or near(pt, town)):
            geo = {"lat": pt["lat"], "lon": pt["lon"], "address": full, "precise": True, "src": "employer" if pt is office else "cartociudad"}
        elif town and (not office["city"] or norm(office["city"]) in norm(loc)):
            geo = {"lat": town["lat"], "lon": town["lon"], "address": full, "precise": False, "src": "city"}
    if not geo and town:
        geo = {"lat": town["lat"], "lon": town["lon"], "address": town["address"], "precise": False, "src": "city"}
    cc = country_of(loc, code) or (town or {}).get("cc", "")
    if not geo:
        return {"country": "es", "anywhere": True} if cc == "ES" else None
    geo["town"] = (town or {}).get("address") or office["city"]
    geo["country"] = "es" if cc == "ES" else "eu"  # "eu" is the page's word for anywhere outside Spain
    if cc == "ES":
        m = munis().get(norm(geo["town"])) or min(munis().values(), key=lambda m: (m["lat"] - geo["lat"]) ** 2 + ((m["lon"] - geo["lon"]) * 0.78) ** 2)
        geo["region"], geo["muni"] = m["region"], m["name"]
    return geo


@lru_cache(maxsize=1)
def _choices():
    """Every place someone can pick: (search text, what is shown, code, is a country). Countries first, then the biggest cities."""
    out = [(norm(n), COUNTRY_NAME[c], c, True) for c, n, *_ in COUNTRIES]
    for line in (SHARED / "cities.tsv").read_text(encoding="utf-8").splitlines():
        if line and line[0] != "#":
            name, cc, _, _, shown = line.split("\t")
            if cc in COUNTRY_NAME:
                out.append((name, f"{shown}, {COUNTRY_NAME[cc]}", cc, False))
    return out


def search(q, most=8):
    """[{label, country, whole}] for what someone typed: "barc" -> Barcelona, Spain. Names that start with it come first, a country
    and a city by turns, so that neither Madrid nor Madagascar hides the other."""
    q = norm(q)
    if not q:
        return []
    countries, cities_, later = {}, {}, {}
    for name, shown, cc, whole in _choices():
        if (hit := name.startswith(q)) or f" {q}" in name:
            (later if not hit else countries if whole else cities_).setdefault(shown, {"label": shown, "country": cc, "whole": whole})
        if len(cities_) >= most:
            break
    first = {p["label"]: p for pair in zip_longest(countries.values(), cities_.values()) for p in pair if p}
    return list((first | {k: v for k, v in later.items() if k not in first}).values())[:most]
