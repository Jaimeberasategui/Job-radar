"""Where jobs are placed, the match level, and the skills that open doors. Nothing goes online.  Run: python tests/test_places_and_fit.py"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
import places as G  # noqa: E402
import requirements as R  # noqa: E402

from radar import app, open_jobs  # noqa: E402

SERRANO = {"street": "Calle de Serrano 19", "city": "Madrid", "postcode": "28001"}


class Places(unittest.TestCase):
    def test_cities_are_found_however_they_are_written(self):
        for loc, code, want in (
            ("Madrid, Community of Madrid, Spain", None, ("ES", 40.4)),
            ("München", "DE", ("DE", 48.1)),
            ("Sevilla, ES", "ES", ("ES", 37.4)),
            ("London, England, gb", "GB", ("GB", 51.5)),
            ("London, Ontario", "CA", ("CA", 43.0)),
            ("Valencia", "ES", ("ES", 39.4)),
            ("Paris (remote)", "FR", ("FR", 48.9)),
            ("Greater Barcelona Metropolitan Area, Spain", None, ("ES", 41.4)),
        ):
            c = G.city(loc, code)
            self.assertEqual((c["cc"], round(c["lat"], 0)), (want[0], round(want[1], 0)), loc)

    def test_a_country_alone_gets_no_pin(self):
        self.assertIsNone(G.locate("Germany", "DE"))
        self.assertIsNone(G.locate("Remote job (remote)"))
        self.assertEqual(G.locate("Spain (remote)", "ES"), {"country": "es", "anywhere": True})

    def test_a_city_is_never_called_an_exact_address(self):
        g = G.locate("Madrid, Spain", "ES")
        self.assertEqual((g["precise"], g["src"], g["region"], g["muni"]), (False, "city", "13", "Madrid"))
        g = G.locate("Paris, France", "FR", {"street": "9 rue Martel", "city": "Paris", "postcode": ""})
        self.assertEqual((g["precise"], g["address"]), (False, "9 rue Martel, Paris"))

    def test_the_employers_own_coordinates_are_used_only_near_the_job(self):
        o = {**SERRANO, "lat": 40.4259, "lon": -3.688}
        self.assertTrue(G.locate("Madrid, Spain", "ES", o)["precise"])
        self.assertFalse(G.locate("Barcelona, Spain", "ES", o)["precise"])

    def test_the_address_service_must_agree_on_town_street_and_number(self):
        row = {"type": "portal", "muni": "Madrid", "portalNumber": 19, "address": "CALLE SERRANO 19, Madrid", "lat": 40.4259, "lng": -3.688}
        ask = lambda **k: G.carto(SERRANO, lambda url: [{**row, **k}])  # noqa: E731
        self.assertEqual(ask(), {"lat": 40.4259, "lon": -3.688})
        seen = []
        G.carto({**SERRANO, "street": "C/ Serrano, 19, 3º B"}, lambda url: seen.append(url) or [])
        self.assertIn("q=Calle+Serrano%2C+19%2C+Madrid", seen[0])
        for wrong in ({"muni": "Algete"}, {"portalNumber": 18}, {"address": "CALLE GOYA 19"}, {"type": "callejero"}):
            self.assertEqual(ask(**wrong), {"miss": True}, wrong)

    def test_only_a_street_with_a_number_is_an_address(self):
        for street in ("Madrid", "Hybrid", None, "28001", "https://x.com/1"):
            self.assertIsNone(G.clean_office({"street": street, "city": "Madrid"}), street)
        page = {
            "jobLocation": [
                {"address": {"streetAddress": "Main St 1", "addressLocality": "Berlin"}},
                {"address": {"streetAddress": "Calle Goya 2", "addressLocality": "Madrid"}},
            ]
        }
        self.assertEqual(G.office_of(page, "Madrid, Spain")["street"], "Calle Goya 2")
        self.assertIsNone(G.office_of(page, "Lisbon"))

    def test_the_address_is_kept_when_an_ad_is_read(self):
        page = (
            '<script type="application/ld+json">'
            + json.dumps(
                {"@type": "JobPosting", "description": "x", "jobLocation": {"address": {"streetAddress": "Calle de Serrano 19", "addressLocality": "Madrid"}}}
            )
            + "</script>"
        )
        r = {"url": "https://x.softgarden.io/1", "ats": "softgarden", "location": "Madrid"}
        with mock.patch.object(open_jobs, "get", return_value=(page, r["url"])):
            self.assertEqual(open_jobs.read_ad(r), "x")
        self.assertEqual(r["office"]["street"], "Calle de Serrano 19")

    def test_saved_pins_from_before_are_replaced_when_the_app_starts(self):
        d = Path(tempfile.mkdtemp())
        old = {
            "reqs": app.REQS,
            "jobs": [{"id": "1", "location": "Madrid, Spain", "geo": {"lat": 40.5, "lon": -3.6, "address": "from Google", "precise": True}}],
        }
        for p in ("zed/site/jobs.json", "zed/past/2026-12-01-101010/jobs.json"):
            (d / p).parent.mkdir(parents=True)
            (d / p).write_text(json.dumps(old), encoding="utf-8")
        with mock.patch.object(app, "PEOPLE", d):
            app.update_old_results()
        for p in ("zed/site/jobs.json", "zed/past/2026-12-01-101010/jobs.json"):
            self.assertEqual(json.loads((d / p).read_text(encoding="utf-8"))["jobs"][0]["geo"]["address"], "Madrid", p)


def item(kind, label, status="met", must=True):
    return {"kind": kind, "label": label, "status": status, "must": must, "ask": label}


class Fit(unittest.TestCase):
    def level(self, *items):
        return R.fit_of({"items": list(items)})

    def test_levels(self):
        met = [item("skill", s) for s in "abcd"]
        self.assertEqual(self.level(*met), "strong")
        self.assertEqual(self.level(*met, item("language", "German", "missing")), "good")  # one real blocker is never "strong"
        self.assertEqual(self.level(*met[:1], item("skill", "x", "missing"), item("skill", "y", "missing")), "stretch")
        self.assertIsNone(self.level(*met[:2]))  # too little to judge
        self.assertEqual(self.level(*met, item("years", "3+ years of experience", "missing")), "stretch")

    def test_experience_out_of_reach(self):
        def asked(text):
            job = {"description": "We are a company that builds things for people. " * 5 + "\n" + text}
            return R.years_asked(job, R.compare(job, R.cv_facts({}, {"languages": ["en"], "years_experience": 0})))

        for text, n in (
            ("Requirements:\n- 2-3 years of experience in sales", 2),
            ("Vous justifiez d'au moins 3 ans d'expérience en gestion de projets", 3),
            ("Mínimo 2 años de experiencia", 2),
            ("Requirements:\n- Minimum 1 year of experience in data, and 2-3 years of experience in consulting", 2),
            ("An extra day of holiday after five years with us", None),
            ("Our company has 30 years of experience in pharma", None),
        ):
            self.assertEqual(asked(text), n, text)
        far = [(asks, have) for asks, have in ((1, 0), (2, 0), (2, 1), (3, 1), (5, 4), (6, 4), (10, 8), (11, 8)) if R.out_of_reach(asks, have)]
        self.assertEqual(far, [(2, 0), (3, 1), (6, 4), (11, 8)])
        self.assertFalse(R.out_of_reach(None, 0))

    def test_roles_out_of_reach_are_listed_but_never_a_best_pick(self):
        code = (
            "import sys; sys.argv=['build.py','--person','example']; sys.path.insert(0,'engine'); import build as b; b.FACTS['years']=0; b.FACTS.pop('compared',None)\n"
            "title=b.PREF['roles'][0]; region=b.P['locations'][0]['label']\n"
            "def row(ask):\n"
            "    j={'title':title,'company':'Acme','region':region,'location':region,'description':'We build useful things for people here. '*8+'\\nRequirements:\\n- '+ask}\n"
            "    r=b.score(j,{},{}); return {'sc':r[0],'cat':r[1],'ctype':'corporate','yrs':r[6],'j':j}\n"
            "near,far=row('1 year of experience in a team'),row('3+ years of experience in a team')\n"
            "print(b.in_reach(near),b.in_reach(far),b.good(far),far['sc']<=b.FAR_SCORE,near['sc']>far['sc'])"
        )
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.split(), ["True", "False", "True", "True", "True"], r.stderr[-800:])

    def test_skills_that_open_doors(self):
        ads = {}

        def job(i, *missing):
            ads[i] = {"status": "ok", "met": 1, "total": 3, "items": [item("skill", "Excel"), *missing]}
            return {"job_id": i}

        sql, de, deg = item("skill", "SQL", "missing"), item("language", "German", "missing"), item("degree", "MSc", "missing")
        raw = [job("1", sql), job("2", sql, de), job("3", de, deg), job("4", deg), job("5", item("skill", "Go", "missing", False))]
        site = {"jobs": [{"id": "1"}, {"id": "3"}], "pool": {j["job_id"]: 50 for j in raw}}
        with mock.patch.object(R, "compare", lambda j, facts: ads[j["job_id"]]):
            R.doors(site, raw, {"readable": True})
        got = site["doors"]
        self.assertEqual([(d["label"], d["asked"], d["last"]) for d in got], [("SQL", 2, 1), ("German", 2, 0)])
        self.assertEqual((got[0]["jobs"], got[1]["jobs"], site["doors_of"]), (["1"], ["3"], 5))  # counted over all, listed only if on the page


if __name__ == "__main__":
    unittest.main()
