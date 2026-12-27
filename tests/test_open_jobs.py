"""The free job source. Nothing here goes online.  Run: python tests/test_open_jobs.py"""

import json
import sys
import tempfile
import time
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from radar import open_jobs as O  # noqa: E402

P = {
    "years_experience": 1,
    "queries_core": ["Junior Data Analyst", "Founder's Associate"],
    "queries_hubs": ["Nurse"],
    "locations": [
        {"label": "London", "linkedin": "London, England, United Kingdom", "queries": "core", "bucket": "europe"},
        {"label": "Munich", "linkedin": "Munich, Bavaria, Germany", "queries": "hubs", "bucket": "europe", "country": "DE"},
        {"label": "Remote EU", "linkedin": "European Union", "queries": "core", "bucket": "remote", "country": "EU"},
    ],
}
TODAY = date.today()


def row(url, title, company="Acme", place=0, days=1, **k):
    return {
        "url": url,
        "title": title,
        "company": company,
        "location": "London",
        "is_remote": False,
        "ats": "ashby",
        "place": place,
        "posted_at": (TODAY - timedelta(days=days)).isoformat(),
        "salary_min": None,
        "salary_max": None,
        "salary_currency": None,
        "salary_period": None,
        "employment_type": None,
        **k,
    }


class Plan(unittest.TestCase):
    def test_level_words_are_left_out_of_the_title_search(self):
        self.assertEqual(O.phrases(["Junior Data Analyst", "data analyst", "Graduate Trainee"]), [{"data", "analyst"}, {"graduate", "trainee"}])

    def test_places(self):
        london, munich, eu = O.places(P)
        self.assertEqual((london["cities"], london["countries"]), (["london"], ["GB"]))
        self.assertIn("munchen", munich["cities"])
        self.assertTrue(eu["remote"] and "ES" in eu["countries"] and not eu["cities"])


def job_file(rows):
    """A list on disk, the way radar/job_list.py keeps it. rows: (url, title, location, country, remote)"""
    import duckdb

    f = Path(tempfile.mkdtemp()) / "ashby.parquet"
    c = duckdb.connect()
    c.execute("""CREATE TABLE t(url VARCHAR, title VARCHAR, location VARCHAR, country_iso VARCHAR, is_remote BOOLEAN, posted_at VARCHAR, company VARCHAR
              DEFAULT 'Acme', salary_min DOUBLE, salary_max DOUBLE, salary_currency VARCHAR, salary_period VARCHAR, employment_type VARCHAR)""")
    c.executemany("INSERT INTO t(url,title,location,country_iso,is_remote) VALUES (?,?,?,?,?)", rows)
    c.execute(f"COPY t TO '{f.as_posix()}'")
    c.close()
    return f


class Titles(unittest.TestCase):
    def test_only_the_right_place_title_and_level(self):
        rows = [
            ("ok", "Data Analyst", "London, UK", "GB", False),
            ("canada", "Data Analyst", "London, Ontario", "CA", False),
            ("senior", "Senior Data Analyst", "London, UK", "GB", False),
            ("other", "Database Admin", "London, UK", "GB", False),
            ("umlaut", "Nurse (m/w/d)", "München", "DE", False),
            ("remote", "Data Analyst", "Porto", "PT", True),
            ("office", "Data Analyst", "Porto", "PT", False),
            ("no country", "Data Analyst", "London", None, False),
        ]
        got = O.titles(P, O.places(P), [job_file(rows)])
        self.assertEqual({r["url"]: r["place"] for r in got}, {"ok": 0, "umlaut": 1, "remote": 2, "no country": 0})
        self.assertEqual({r["ats"] for r in got}, {"ashby"})

    def test_a_role_that_is_named_like_a_senior_word_is_still_found(self):
        who = {**P, "queries_core": ["Project Manager"], "preferences": {"level": "entry", "roles": ["Project Manager"]}}
        rows = [("pm", "Project Manager", "London", "GB", False), ("head", "Head of Project Manager Office", "London", "GB", False)]
        self.assertEqual([r["url"] for r in O.titles(who, O.places(who), [job_file(rows)])], ["pm"])

    def test_a_rule_that_cannot_be_read_does_not_stop_the_search(self):
        who = {**P, "role_families": [["Broken", "analyst(?=x)", 1], ["Broken too", "(", 1], ["Chef", r"\bchef\b", 1]]}
        rows = [("chef", "Chef de partie", "London", "GB", False), ("a", "Data Analyst", "London", "GB", False)]
        self.assertEqual({r["url"] for r in O.titles(who, O.places(who), [job_file(rows)])}, {"chef", "a"})

    def test_few_matches_in_a_city_brings_in_the_rest_of_its_country(self):
        rows = [
            ("city", "Data Analyst", "London", "GB", False),
            ("country", "Data Analyst", "Leeds", "GB", False),
            ("abroad", "Data Analyst", "Oslo", "NO", False),
        ]
        with (
            mock.patch.object(O.job_list, "refresh", return_value=[]),
            mock.patch.object(O.job_list, "files", return_value=[job_file(rows)]),
            mock.patch.object(O, "read_all", side_effect=lambda rows, until: ({r["url"]: "What you do. " * 30 for r in rows}, {})),
        ):
            found = O._fetch(P | {"locations": P["locations"][:1]})
        self.assertEqual([(j["url"], j["wider"]) for j in found["jobs"]], [("city", False)])  # the same company and title counts once
        self.assertEqual((found["matched"], found["listed"]), (2, 3))

    def test_a_quote_in_a_place_cannot_break_the_query(self):
        self.assertEqual(O.lit("L'Aquila"), "'L''Aquila'")

    def test_places_share_the_first_ads_and_nothing_is_lost(self):
        rows = [row(f"a{i}", f"Analyst {i}") for i in range(20)] + [row(f"b{i}", "Analyst", f"Co {i}", place=1) for i in range(3)]
        got = [r["url"] for r in O.choose(rows, 2)]
        first = got[: O.PER_COMPANY + 3]
        self.assertEqual((sum(u[0] == "a" for u in first), sum(u[0] == "b" for u in first)), (O.PER_COMPANY, 3))
        self.assertEqual(sorted(got), sorted(r["url"] for r in rows))

    def test_exact_titles_come_before_broad_ones(self):
        rows = [row("broad", "Clerk", "B", days=1, tier=1), row("exact", "Data Analyst", "C", days=20, tier=0)]
        self.assertEqual([r["url"] for r in O.choose(rows, 1)], ["exact", "broad"])


class Reading(unittest.TestCase):
    def test_html_becomes_one_requirement_per_line(self):
        self.assertEqual(O.text_of("<h3>You</h3><ul><li><p>Python &amp; SQL</p></li><li>French</li></ul><script>x()</script>"), "You\n- Python & SQL\n- French")
        self.assertEqual(O.text_of("&lt;p&gt;Hi&lt;/p&gt;"), "Hi")

    def test_the_description_comes_from_the_page_data(self):
        page = '<script type="application/ld+json">{"@graph":[{"@type":"JobPosting","description":"<p>Do it</p>"}]}</script>'
        self.assertEqual(O.posting(page), "<p>Do it</p>")
        self.assertIsNone(O.posting("<html>closed</html>"))

    def test_page_marks_dates_and_ads_that_ended(self):
        page = (
            '<div><span itemprop="description"><span>Do <b>it</b></span> well</span><meta itemprop="datePosted" content="Mon Dec 07 00:00:00 UTC 2026"></div>'
        )
        self.assertEqual(O.micro(page, "description"), "<span>Do <b>it</b></span> well")
        self.assertEqual(O.day_of(O.micro(page, "datePosted")), "2026-12-07")
        undated = row("u", "x", posted_at=None)
        O.dates(undated, TODAY.isoformat())
        self.assertEqual(undated["posted_at"], TODAY.isoformat())
        for posted, until in ((None, "2020-01-01"), ("2020-01-01", None)):
            with self.assertRaises(ValueError):
                O.dates(row("u", "x", posted_at=None), posted, until)

    def test_private_addresses_are_refused(self):
        for u in ("http://example.com/x", "https://127.0.0.1/x", "https://localhost/x", "https://192.168.1.1/x", "file:///etc/passwd"):
            with self.assertRaises(ValueError, msg=u):
                O.public(u)

    def test_a_system_that_says_slow_down_is_left_alone(self):
        calls = []

        def ad(r):
            calls.append(r["url"])
            if "workday" in r["url"]:
                raise urllib.error.HTTPError(r["url"], 429, "slow down", {}, None)
            return "text"

        rows = [row(f"https://co{i}.myworkdayjobs.com/{i}", "x") for i in range(30)] + [row(f"https://jobs.ashbyhq.com/{i}", "x") for i in range(9)]
        with mock.patch.object(O, "read_ad", ad):
            out, failed = O.read_all(rows, time.time() + 20)
        self.assertEqual(len(out), 9)
        self.assertLessEqual(sum("workday" in u for u in calls), 2)

    def test_unclear_pay_is_not_shown(self):
        self.assertIsNone(O.salary_text(row("u", "x", salary_min=60, salary_max=85, salary_currency="PLN")))
        self.assertEqual(O.salary_text(row("u", "x", salary_min=35000, salary_max=45000, salary_currency="EUR")), "35,000 EUR - 45,000 EUR per year")


class Joining(unittest.TestCase):
    def test_a_job_linkedin_already_gave_is_not_added_twice(self):
        d = Path(tempfile.mkdtemp())
        (d / "data").mkdir()
        raw = d / "data" / "raw.json"
        raw.write_text(
            json.dumps({"jobs": [{"title": "Data Analyst", "company": "Acmé"}, {"title": "Old", "company": "X", "source": "open"}]}), encoding="utf-8"
        )
        O.add_open_jobs(
            d,
            {
                "jobs": [{"title": "Data analyst ", "company": "Acme", "source": "open"}, {"title": "Nurse", "company": "Acme", "source": "open"}],
                "matched": 2,
                "listed": 9,
                "waiting": [],
                "unread": {},
                "seconds": 1,
                "errors": [],
            },
        )
        self.assertEqual([j["title"] for j in json.loads(raw.read_text(encoding="utf-8"))["jobs"]], ["Data Analyst", "Nurse"])

    def test_slow_lists_leave_the_ads_their_own_time(self):
        with (
            mock.patch.object(O, "LISTS", 0),
            mock.patch.object(O.job_list, "refresh", return_value=["slow"]),
            mock.patch.object(O.job_list, "files", return_value=[job_file([("https://a.co/1", "Data Analyst", "London", "GB", False)])]),
            mock.patch.object(O, "read_all", return_value=({}, {})) as read,
        ):
            O._fetch(P)
        self.assertGreater(read.call_args[0][1] - time.time(), O.SECONDS - 5)

    def test_find_more_reads_the_next_ones_and_remembers_the_rest(self):
        d = Path(tempfile.mkdtemp())
        (d / "data").mkdir()
        wait = [row(f"u{i}", "Data Analyst", f"Co {i}", region="London", bucket="home", wider=False, country_iso="GB") for i in range(5)]
        (d / "data" / "waiting.json").write_text(json.dumps(wait), encoding="utf-8")
        (d / "data" / "raw.json").write_text(json.dumps({"jobs": [{"title": "Data Analyst", "company": "Co 0"}]}), encoding="utf-8")
        with (
            mock.patch.object(O, "NEXT_JOBS", 3),
            mock.patch.object(O, "read_all", side_effect=lambda rows, until: ({r["url"]: "What you do. " * 30 for r in rows}, {})),
        ):
            self.assertEqual([O.read_more(d), O.read_more(d), O.read_more(d)], [2, 2, 0])
        self.assertEqual(len(json.loads((d / "data" / "raw.json").read_text(encoding="utf-8"))["jobs"]), 5)

    def test_a_broken_source_never_stops_the_search(self):
        with mock.patch.object(O, "_fetch", side_effect=RuntimeError("down")):
            f = O.fetch(P)
        self.assertEqual((f["jobs"], len(f["errors"])), ([], 1))


if __name__ == "__main__":
    unittest.main()
