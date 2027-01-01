"""Roles, places, the answers people give, the daily list and the free plan. Nothing here goes online.
Run: python tests/test_answers_and_plan.py"""

import json
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
import places  # noqa: E402
import roles  # noqa: E402

from radar import app, job_list, open_jobs, steps  # noqa: E402

EXAMPLE = json.loads((ROOT / "people" / "example" / "data" / "profile.json").read_text(encoding="utf-8"))


def answered(**a):
    d = Path(tempfile.mkdtemp())
    (d / "data").mkdir()
    (d / "data" / "profile.json").write_text(json.dumps(EXAMPLE), encoding="utf-8")
    return steps.apply_answers(d, a), d


class Roles(unittest.TestCase):
    def says(self, role, title, terms=()):
        return bool(re.search(roles.family(role, terms=terms)[1], roles.plain(title)))

    def test_seven_fields_to_start_from(self):
        self.assertEqual(len(roles.CLASSIC), 7)
        for name, title in (("Sales", "Comercial de zona"), ("Healthcare", "Enfermero/a UCI"), ("Software development", "Softwareentwickler (m/w/d)")):
            self.assertTrue(self.says(name, title), title)

    def test_a_typed_role_matches_its_forms_but_not_its_neighbours(self):
        self.assertTrue(self.says("Nurse", "Registered Nurses, nights"))
        self.assertTrue(self.says("Enfermera", "Enfermero/a de quirófano"))
        self.assertFalse(self.says("Enfermera", "Auxiliar de enfermería"))
        self.assertTrue(self.says("C++ developer", "Senior C++ Developer"))

    def test_search(self):
        self.assertIn("Data Analyst", roles.search("data an"))
        self.assertEqual(roles.search(""), [])


class Places(unittest.TestCase):
    def labels(self, q):
        return [p["label"] for p in places.search(q)]

    def test_cities_and_countries(self):
        self.assertEqual(self.labels("barcelona")[0], "Barcelona, Spain")
        self.assertEqual(self.labels("mex")[:2], ["Mexico", "Mexico City, Mexico"])
        self.assertIn("Madrid, Spain", self.labels("mad")[:2])
        self.assertIn("Munich, Germany", self.labels("münch"))
        self.assertEqual(self.labels("zzzz"), [])


class Answers(unittest.TestCase):
    def test_the_first_place_leads_and_nothing_is_assumed_from_the_cv(self):
        P, _ = answered(roles=["Nurse"], places=["Lyon, France", "Porto, Portugal"], mode="any", goal="long_term", months="6+")
        self.assertEqual([l["label"] for l in P["locations"]][:2], ["Lyon", "Porto"])
        self.assertEqual([b["label"] for b in P["buckets"]], ["France", "Portugal", "Remote or hybrid"])
        self.assertEqual((P["role_labels"], P["preferences"]["goals"], P["preferences"]["months"]), (["Nurse"], ["long_term"], "6+"))
        self.assertIn("nurse", P["queries_core"])
        self.assertIn("more than six months", steps.preferences_text(P))

    def test_work_status_and_start(self):
        P, _ = answered(roles=["Nurse"], places=["Lyon, France"], work="studying", start="3+")
        self.assertIn("still studying", steps.preferences_text(P))
        self.assertIn("more than three months", steps.preferences_text(P))
        odd, _ = answered(roles=["Nurse"], places=["Lyon, France"], work=["x"], start=3)
        self.assertEqual((odd["preferences"]["work"], odd["preferences"]["start"]), ("", ""))

    def test_ways_of_working(self):
        office, _ = answered(roles=["Sales"], places=["Spain"], mode="office")
        remote, _ = answered(roles=["Sales"], places=["Mexico"], mode="remote")
        self.assertFalse(any(l["bucket"] == "remote" for l in office["locations"]))
        self.assertEqual({l["bucket"] for l in remote["locations"]}, {"remote"})
        self.assertEqual((office["picks_per_bucket"], remote["picks_per_bucket"]), (15, 15))
        self.assertEqual(open_jobs.places(office)[0]["cities"], [])  # the whole country

    def test_strange_answers_are_ignored(self):
        P, d = answered(
            roles=["  ", 7, "Chef"] + ["x" * 500],
            places=["Nowhere, Atlantis", None, "Rome, Italy"],
            goal="<b>",
            months=3,
            level={},
            salary_min_k="many",
            priorities="cv",
            stage=[],
        )
        self.assertEqual(([l["label"] for l in P["locations"]][0], P["preferences"]["goals"], P["preferences"]["salary_min_k"]), ("Rome", [], 0))
        self.assertTrue(all(len(r) <= 60 for r in P["role_labels"]))

    def test_changing_the_answers_starts_from_the_cv_again(self):
        _, d = answered(roles=["Chef"], places=["Rome, Italy"])
        P = steps.apply_answers(d, {"roles": ["Nurse"], "places": ["Oslo, Norway"], "mode": "office"})
        self.assertEqual((P["role_labels"], [l["label"] for l in P["locations"]]), (["Nurse"], ["Oslo"]))
        self.assertNotIn("chef", P["queries_core"])

    def test_names_in_other_languages_are_asked_for_once(self):
        _, d = answered(roles=["Zookeeper"], places=["Madrid, Spain"], mode="office")
        with mock.patch(
            "radar.llm.ask_json", return_value={"roles": [{"role": "Zookeeper", "names": [{"name": "Cuidador de animales", "is": "the same job"}]}]}
        ) as ask:
            steps.name_roles(d)
            steps.name_roles(d)
        self.assertEqual(ask.call_count, 1)
        P = json.loads((d / "data" / "profile.json").read_text(encoding="utf-8"))
        self.assertTrue(re.search(P["role_families"][0][1], "cuidadora de animales"))

    def test_other_names_never_widen_a_role(self):
        _, d = answered(roles=["Production Manager"], places=["Madrid, Spain"], mode="office")
        same, wider = "the same job", "a wider job"
        names = [("Jefe de Producción", same), ("Operations Manager", same), ("Plant Manager", wider), ("Responsable de Producción", same)]
        said = {"roles": [{"role": "Production Manager", "names": [{"name": n, "is": i} for n, i in names]}]}
        with mock.patch("radar.llm.ask_json", return_value=said):
            steps.name_roles(d)
        rx = json.loads((d / "data" / "profile.json").read_text(encoding="utf-8"))["role_families"][0][1]
        found = [t for t in ("production manager", "jefe de produccion", "operations manager", "hr operations manager", "plant manager") if re.search(rx, t)]
        self.assertEqual(found, ["production manager", "jefe de produccion"])

    def test_a_role_in_a_language_the_rules_dont_know_keeps_its_names(self):
        drivers = ["Driver", "Conductor", "Delivery Driver"]
        self.assertEqual(roles.same_job("Chofer", drivers), drivers)
        self.assertEqual(roles.same_job("Nurse", ["Enfermera", "Registered Nurse"]), ["Enfermera", "Registered Nurse"])

    def test_a_job_of_a_few_months_is_told_to_claude(self):
        said = steps.work_text({"years_experience": 0, "work_so_far": "Associate at a firm since August 2026 (4 months)"})
        self.assertIn("since August 2026 (4 months)", said)
        self.assertIn(time.strftime("%B %Y"), said)

    def test_fifteen_picks_however_many_areas(self):
        top = [{"id": f"{b}{i}", "bucket": b, "rank": i} for b in "ab" for i in range(1, 9)]
        out = steps.spread(top, 15)
        self.assertEqual((len(out), [t["rank"] for t in out if t["bucket"] == "a"]), (15, list(range(1, 9))))


class DailyList(unittest.TestCase):
    def test_a_download_that_fails_keeps_the_last_copy(self):
        with mock.patch.object(job_list, "FOLDER", Path(tempfile.mkdtemp())), mock.patch.object(job_list, "SOURCES", ["ashby"]):
            job_list.path_of("ashby").write_bytes(b"yesterday")
            with (
                mock.patch.object(job_list, "age", return_value=job_list.FRESH + 1),
                mock.patch.object(job_list, "copy", side_effect=OSError("down")),
                mock.patch.object(job_list.time, "sleep"),
            ):
                job_list.refresh(time.time() + 5)
            self.assertEqual(job_list.path_of("ashby").read_bytes(), b"yesterday")
            with mock.patch.object(job_list, "copy") as copy:
                job_list.refresh(time.time() + 5)
            copy.assert_not_called()  # today's copy is already here


class FreePlan(unittest.TestCase):
    def setUp(self):
        self.people = Path(tempfile.mkdtemp())
        site = self.people / "ann" / "site"
        site.mkdir(parents=True)
        jobs = [{"id": f"j{i}", "company": f"Secret Co {i}", "title": f"Role {i}", "score": 90 - i} for i in range(60)]
        data = {
            "jobs": jobs,
            "top15": [{"id": f"j{i}"} for i in range(12)],
            "pool": {j["id"]: 1 for j in jobs},
            "more": {"ready": 40, "unread": 9},
            "growth": {"Secret Co 50": {}},
            "doors": [{"label": "SQL", "jobs": ["j1", "j50"]}],
            "outreach": [{"company": "Secret Co 40"}],
        }
        (site / "jobs.json").write_text(json.dumps(data), encoding="utf-8")
        for m in (mock.patch.object(app, "PEOPLE", self.people), mock.patch.object(app.Handler, "log_message", lambda *a: None)):
            m.start()
            self.addCleanup(m.stop)
        srv = app.http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

    def get(self, path, body=None):
        r = urllib.request.Request(self.url + path, data=body, headers={"Content-Type": "application/json"} if body else {})
        try:
            with urllib.request.urlopen(r, timeout=10) as f:
                return f.status, f.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_free_shows_fifteen_and_only_the_number_of_the_rest(self):
        with mock.patch.dict("os.environ", {"RADAR_PLAN": "free"}):
            for path in ("jobs.json", "jobs.json?x=1", "JOBS.JSON", "jobs.json.", "jobs.json%20", "jobs.json::$DATA", "%6aobs.json"):
                code, text = self.get("/p/ann/" + path)
                self.assertFalse("Secret Co 15" in text or "j50" in text or "Secret Co 40" in text, path)
            site = json.loads(self.get("/p/ann/jobs.json")[1])
            self.assertEqual((len(site["jobs"]), site["locked"]), (15, 45 + 40))
            self.assertEqual(self.get("/api/more/ann", b"{}")[0], 403)

    def test_the_full_plan_shows_everything(self):
        with mock.patch.dict("os.environ", {"RADAR_PLAN": ""}):
            site = json.loads(self.get("/p/ann/jobs.json")[1])
        self.assertEqual((len(site["jobs"]), "locked" in site, "pool" in site), (60, False, False))

    def test_a_broken_address_is_not_found(self):
        self.assertEqual(self.get("/p/ann/jobs.json%00")[0], 404)

    def test_more_runs_once_at_a_time_and_says_when_it_fails(self):
        with mock.patch.dict("os.environ", {"RADAR_PLAN": ""}), mock.patch.object(app.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(self.get("/api/more/ann", b"{}")[0], 200)
            run.return_value = mock.Mock(returncode=1, stdout="", stderr="")
            self.assertEqual(self.get("/api/more/ann", b"{}")[0], 400)
            with mock.patch.object(app, "MORE", {"ann"}):
                self.assertEqual(self.get("/api/more/ann", b"{}")[0], 400)
            self.assertEqual(self.get("/api/more/nobody", b"{}")[0], 404)

    def test_suggestions(self):
        d = json.loads(self.get("/api/suggest?kind=places&q=lisb")[1])
        self.assertEqual((d["found"][0], len(d["classic"])), ("Lisbon, Portugal", 7))


if __name__ == "__main__":
    unittest.main()
