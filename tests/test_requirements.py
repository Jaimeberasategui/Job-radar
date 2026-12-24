"""Requirements read from job ads. Each case is a mistake seen on a real ad.  Run: python tests/test_requirements.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from requirements import attach, compare, cv_facts  # noqa: E402

CV = {"sections": [
    {"id": "education", "title": "Education", "entries": [{"sub": "Bachelor in Economics and Data", "right": "Graduated 2026"}]},
    {"id": "experience", "title": "Experience", "entries": [{"bullets": ["Dashboards in Power BI with Python and SQL",
                                                                         "Studied warehouse employee feedback"]}]},
    {"id": "skills", "title": "Skills", "text": "Microsoft Office"}]}
FACTS = cv_facts(CV, {"languages": ["en", "es"], "years_experience": 0})
INTRO = "We build software for hospitals and care about good work. " * 5


def read(*lines, head="Requirements", intro=INTRO):
    r = compare({"description": intro + "\n\n" + head + "\n" + "\n".join("- " + x for x in lines)}, FACTS)
    return {i["label"]: (i["status"], i["must"]) for i in r["items"]}, r


class Requirements(unittest.TestCase):
    def check(self, line, **want):
        got, _ = read(line)
        self.assertEqual(got, {k.replace("_", " "): v for k, v in want.items()}, line)

    def test_cv_words_in_passing_are_not_skills(self):
        self.assertNotIn("Supply chain / logistics", FACTS["skills"])
        self.assertTrue({"Excel", "Power BI", "SQL", "Python"} <= FACTS["skills"])

    def test_plus_covers_only_its_own_clause(self):
        self.check("Fluent Dutch and English, German is a big plus", Dutch=("missing", True), English=("met", True), German=("missing", False))
        got, _ = read("Experience with an ERP (NetSuite preferred)")
        self.assertEqual(got, {"ERP": ("missing", True), "NetSuite": ("missing", False)})

    def test_years(self):
        self.assertEqual(read("2 to 4 years of experience in business analysis")[0]["2+ years of experience"], ("missing", True))
        self.assertEqual(read("1-3 years in operations")[0]["1+ year of experience"], ("close", True))
        self.assertEqual(read("At least eight years of experience in retail")[0]["8+ years of experience"], ("missing", True))
        self.assertEqual(read("Acme is a leader in retail with +20 years of experience")[0], {})

    def test_words_that_only_look_like_skills(self):
        for line in ("A clear approach to audit trails", "Join an agile and dynamic environment", "You excel in fast teams",
                     "Understanding of growth dynamics", "Polish your ideas with care for every detail you ship to customers"):
            self.assertEqual(read(line)[0], {}, line)

    def test_alternatives_are_one_requirement(self):
        self.check("Python or R", **{"Python or R": ("met", True)})
        self.assertEqual(read("Tools such as Tableau, Looker or Power BI")[0], {"Tableau or Looker or Power BI": ("met", True)})

    def test_related_tool_is_close_not_met(self):
        self.check("Tableau", Tableau=("close", True))

    def test_boilerplate_and_the_companys_own_name(self):
        self.assertEqual(read("Applicants will be considered without regard to race; GDPR applies", "Understanding of data warehousing")[0], {})
        ad = {"company": "SAP", "description": INTRO + "\nRequirements\n- Every role at SAP needs Python"}
        self.assertEqual([i["label"] for i in compare(ad, FACTS)["items"]], ["Python"])

    def test_list_ending_in_or_equivalent(self):
        self.assertEqual(read("BI platforms (Tableau, Power BI, Snowflake or equivalent); set data and analytics standards")[0],
                         {"Tableau or Power BI or Snowflake": ("met", True)})
        self.assertEqual(read("Familiarity with dbt is also welcome")[0], {"dbt": ("missing", False)})

    def test_degrees(self):
        self.assertEqual(read("Bachelor's or Master's degree in Economics")[0], {"Bachelor's degree": ("met", True)})
        self.assertEqual(read("Master's degree in finance")[0], {"Master's degree": ("missing", True)})
        self.assertEqual(read("Degree in Nursing")[0], {"Bachelor's degree in health": ("unclear", True)})

    def test_sections(self):
        self.assertEqual(read("Salesforce", head="Nice to have")[0], {"Salesforce": ("missing", False)})
        self.assertEqual(read("SQL", head="What we expect from you")[0], {"SQL": ("met", True)})
        self.assertEqual(read("German lessons and a Python course", head="What we offer")[0], {})

    def test_no_text_is_said_not_scored(self):
        self.assertEqual(compare({"description": ""}, FACTS)["status"], "no_text")

    def test_ad_in_a_language_the_person_does_not_have(self):
        ad = "Wir suchen für unser Team eine Person mit Erfahrung und Freude an der Arbeit. " * 6
        self.assertEqual(compare({"description": ad}, FACTS)["items"][0]["label"], "German")

    def test_count_uses_must_haves_only(self):
        _, r = read("SQL", "Tableau", "Fluent English", "Salesforce is a plus")
        self.assertEqual((r["met"], r["total"]), (2, 3))

    def test_skills_named_in_passing_are_not_asked_for(self):
        self.assertEqual(read("You learn fast and can get into any topic, from logistics to spreadsheets")[0], {})
        self.assertEqual(read("The three of us came from engineering, data, sales and consulting")[0], {})
        self.assertEqual(read("Here, you get to bridge a hardware supply chain with a subscription model")[0], {})
        self.assertEqual(read("Experience from logistics or supply chain roles")[0], {"Supply chain / logistics": ("missing", True)})

    def test_headings_seen_on_real_ads(self):
        for head in ("Is this you?", "You also bring:", "Daarnaast heb je:", "Daarnaast beschik je over:",
                     "The Perfect Match: What It Takes to Succeed at Acme"):
            self.assertEqual(read("SQL", head=head)[0], {"SQL": ("met", True)}, head)
        self.assertEqual(read("You understand how data fits together, even if you've never run a CRM")[0], {})

    def test_not_needed_is_not_a_requirement(self):
        self.assertEqual(read("You don't need experience with a CRM or sales tooling.")[0], {})
        self.assertEqual(read("Up to 2 years in product or a technical role")[0], {})
        self.assertEqual(read("Once you're in, you get access to Customer Success and Python courses")[0], {})

    def test_dutch(self):
        self.assertEqual(read("Circa 1 tot 3 jaar relevante werkervaring")[0], {"1+ year of experience": ("close", True)})
        self.assertEqual(read("Kennis van Salesforce is een pré")[0], {"Salesforce": ("missing", False)})

    def test_every_job_on_the_page_gets_an_answer(self):
        jobs = [{"id": "1"}, {"id": "https://x.example/job"}, {"id": "gone"}]
        ad = INTRO + "\n\nRequirements\n- SQL " + "and care " * 60 + "\n- Tableau\n- Fluent English"
        attach(jobs, [{"job_id": 1, "description": ad}, {"url": "https://x.example/job", "description": "short"}], FACTS)
        self.assertEqual([j["reqs"]["status"] for j in jobs], ["ok", "no_text", "no_text"])
        self.assertEqual((jobs[0]["reqs"]["met"], jobs[0]["reqs"]["total"]), (2, 3))
        self.assertTrue(all(len(i["ask"]) <= 260 for i in jobs[0]["reqs"]["items"]))

    def test_earlier_results_get_the_check_and_keep_the_rest(self):
        import json
        import tempfile
        from unittest import mock
        from radar import app
        ad = INTRO + "\n\nRequirements\n- SQL\n- Tableau\n- Fluent English"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(app, "PEOPLE", Path(tmp)):
            d = Path(tmp) / "alex"
            for sub, name, data in (("data", "raw", {"jobs": [{"job_id": "1", "description": ad}]}), ("data", "cv_base", CV),
                                    ("data", "profile", {"languages": ["en"]}), ("site", "jobs", {"jobs": [{"id": "1", "score": 80}], "top15": [{"id": "1"}]})):
                (d / sub).mkdir(parents=True, exist_ok=True)
                (d / sub / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
            (Path(tmp) / "empty").mkdir()
            app.update_old_results()
            site = json.loads((d / "site" / "jobs.json").read_text(encoding="utf-8"))
            self.assertEqual((site["jobs"][0]["score"], site["top15"]), (80, [{"id": "1"}]))
            self.assertEqual((site["jobs"][0]["reqs"]["met"], site["jobs"][0]["reqs"]["total"]), (2, 3))


if __name__ == "__main__":
    unittest.main()
