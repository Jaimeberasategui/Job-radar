"""Only the chosen roles are searched, skills are named precisely, and certificates fit them. Nothing goes online.
Run: python tests/test_choices_and_skills.py"""

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
import match  # noqa: E402
import requirements as R  # noqa: E402
import roles  # noqa: E402
import skills  # noqa: E402

from radar import app, llm, open_jobs, steps, web_jobs  # noqa: E402

FROM_CV = [
    ["Data Analysis", r"data analy|analytics|anal[iy]st"],
    ["Consulting", "consult|consultor|associate"],
    ["Sales & Business Development", "sales|business develop"],
]


def fam(*chosen):
    return [roles.family(r, FROM_CV) for r in chosen]


class OnlyChosenRoles(unittest.TestCase):
    def test_sales_jobs_stay_out_unless_chosen(self):
        F = fam("Data Analysis", "Consulting")
        for t in ("Sales Consultant", "Business Development Associate", "Account Executive", "Consultor comercial", "Sales Development Representative"):
            self.assertTrue(roles.unasked(t, F), t)
        for t in ("Sales Data Analyst", "Commercial Operations Analyst", "Junior Consultant", "Data Analyst"):
            self.assertFalse(roles.unasked(t, F), t)
        for chosen in ("Sales", "Sales & Business Development", "Account executive"):
            self.assertFalse(roles.unasked("Account Executive", fam(chosen)), chosen)
        self.assertFalse(roles.unasked("Vendedora de tienda", [roles.family("Shop assistant", terms=["Vendedora"])]))
        self.assertFalse(roles.unasked("Sales & Marketing Executive", fam("Marketing")))

    def test_a_shared_word_is_not_a_role(self):
        consulting = fam("Consulting")[0]
        self.assertFalse(roles.belongs("Warehouse Associate", consulting))
        self.assertTrue(roles.belongs("Associate Consultant", consulting))
        self.assertEqual(open_jobs.phrases(["management trainee", "junior data analyst"]), [{"management", "trainee"}, {"data", "analyst"}])

    def test_searches_come_from_the_chosen_roles(self):
        P = {
            "role_families_suggested": FROM_CV,
            "queries_core_suggested": ["Junior Data Analyst", "Business Development Associate", "Consultor junior", "Sales Representative"],
        }
        steps.search_roles(P, ["Data Analysis", "Consulting"])
        self.assertEqual(P["queries_core"], ["data analysis", "consulting", "Junior Data Analyst", "Consultor junior"])

    def test_the_page_never_chooses_roles_and_ends_with_the_button(self):
        page = (ROOT / "web" / "app.html").read_text(encoding="utf-8")
        self.assertNotRegex(page, r"[^T]ROLES=\(A\.roles")  # earlier roles are offered, not chosen
        self.assertIn('$("#go").hidden=!last;', page)
        self.assertIn('i>far?" disabled"', page)


class Goals(unittest.TestCase):
    def test_up_to_three_goals_count(self):
        base = match.weights(match.prefs({}))
        w = match.weights(match.prefs({"preferences": {"goals": ["salary", "balance", "income"]}}))
        self.assertEqual((w["pay"] - base["pay"], w["place"] - base["place"], w["cv"] - base["cv"]), (1.5, 1, 1))
        old = match.weights(match.prefs({"preferences": {"goal": "balance"}}))
        self.assertEqual(old["place"] - base["place"], 1)

    def test_goals_are_checked_when_saved(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "data").mkdir()
            P = {"locations": [], "queries_core": [], "queries_hubs": [], "role_labels": ["Data Analysis"], "role_families": FROM_CV}
            (d / "data" / "profile.json").write_text(json.dumps(P), encoding="utf-8")
            with mock.patch.object(steps, "search_places", lambda P, a: None):
                got = steps.apply_answers(d, {"roles": ["Data Analysis"], "goals": ["salary", "x", "growth", "balance", "switch"]})
        self.assertEqual(got["preferences"]["goals"], ["salary", "growth"])  # the first three, and only known ones
        self.assertIn("a better salary, career growth", steps.preferences_text(got))


class PreciseSkills(unittest.TestCase):
    def test_a_wide_skill_is_named_as_the_ad_does(self):
        names = lambda label, *lines, cv="": [n for n, *_ in skills.specifics(label, "", list(lines), cv)]  # noqa: E731
        self.assertEqual(
            names("Sales experience", "Experience with cold calling and closing deals"),
            ["Cold calling and outbound prospecting", "Negotiating and closing deals"],
        )
        self.assertEqual(names("Tableau", "You know Tableau"), ["Tableau"])
        self.assertEqual(names("Consulting", "Experience in consulting"), [])  # too vague to act on
        self.assertEqual(names("Consulting", "You run client workshops", cv="Ran workshops for clients"), [])
        for label in skills.SPECIFIC:
            self.assertIn(label, R.FAMILY)

    def test_doors_are_precise_and_explain_themselves(self):
        ad = (
            "About us\nWe build useful things for people all over Europe and we like it. " * 3
            + "\nRequirements:\n- You have sales experience, cold calling included\n- You know Excel well\n- You speak fluent English\n"
        )
        jobs = [{"job_id": str(i), "company": f"Co {i}", "title": "Analyst", "description": ad} for i in range(3)]
        site = {"jobs": [{"id": "0"}], "pool": {"0": 60, "1": 50, "2": 40}}
        facts = R.cv_facts({"sections": [{"id": "s", "title": "Skills", "items": [{"text": "Excel, English"}]}]}, {"languages": ["en"], "years_experience": 0})
        R.doors(site, jobs, facts)
        d = site["doors"][0]
        self.assertEqual((d["label"], d["area"], d["asked"], d["last"], d["jobs"]), ("Cold calling and outbound prospecting", "Sales experience", 3, 3, ["0"]))
        self.assertIn("cold calling", d["say"]["text"])
        self.assertEqual(d["cert"]["name"], "Inbound Sales")

    def test_certificates_fit_the_skill_and_the_cv(self):
        self.assertIsNone(skills.certificate("Cloud (AWS / Azure / GCP)", name="Google Cloud basics"))
        self.assertEqual(skills.certificate("Cloud (AWS / Azure / GCP)", name="AWS basics")["by"], "AWS Educate")
        self.assertIsNone(skills.certificate("Consulting", "BCG Strategy Consulting Virtual Experience"))
        self.assertIsNone(skills.certificate("Payroll"))
        for c in skills._certificates():
            self.assertTrue(c["url"].startswith("https://") and c["gives"] in ("certificate", "badge") and re.compile(c["has"]))
            for s in c["skills"]:
                self.assertTrue(s in R.FAMILY or s == "English", s)
            for s in c.get("only", []):
                self.assertTrue(any(s == n for v in skills.SPECIFIC.values() for n, _ in v) or s in R.FAMILY, s)


class Progress(unittest.TestCase):
    def at(self, *lines):
        app.JOBS["nobody"] = {"proc": mock.Mock(poll=lambda: None), "lines": lines, "kind": "run", "started": 0}
        self.addCleanup(app.JOBS.pop, "nobody", None)
        return app.progress("nobody", app.current("nobody"))

    def test_something_is_always_running(self):
        self.assertEqual(self.at()["now"], [self.at()["steps"][0]])
        between = self.at("> employers' hiring systems (free)", "[done] employers' hiring systems (free)")
        self.assertEqual((len(between["now"]), between["now"][0] in between["done"]), (1, False))

    def test_it_says_what_was_found(self):
        self.assertIn("4,580 open jobs fit", self.at("  4580 open jobs fit the roles and places, reading the best 720")["detail"])
        self.assertEqual(self.at("> employers")["detail"], "")

    def test_pages_are_read_together_and_a_failed_batch_is_reported(self):
        def read(P, pages):
            if pages[0] == 40:
                raise llm.LLMError("busy")
            return [{"page": 0}, {"page": 99}]

        errors: list[str] = []
        with mock.patch.object(web_jobs, "read_pages", read):
            rows = web_jobs.read_all({}, list(range(90)), errors)
        self.assertEqual(([r["page"] for r in rows], errors), ([0, 80], ["busy"]))


if __name__ == "__main__":
    unittest.main()
