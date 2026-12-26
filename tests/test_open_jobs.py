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

P = {"years_experience": 1, "queries_core": ["Junior Data Analyst", "Founder's Associate"], "queries_hubs": ["Nurse"], "locations": [
    {"label": "London", "linkedin": "London, England, United Kingdom", "queries": "core", "bucket": "europe"},
    {"label": "Munich", "linkedin": "Munich, Bavaria, Germany", "queries": "hubs", "bucket": "europe", "country": "DE"},
    {"label": "Remote EU", "linkedin": "European Union", "queries": "core", "bucket": "remote", "country": "EU"}]}
TODAY = date.today()


def row(url, title, company="Acme", place=0, days=1, **k):
    return {"url": url, "title": title, "company": company, "location": "London", "is_remote": False, "ats": "ashby", "place": place,
            "posted_at": (TODAY - timedelta(days=days)).isoformat(), "salary_min": None, "salary_max": None, "salary_currency": None,
            "salary_period": None, "employment_type": None, **k}


class Plan(unittest.TestCase):
    def test_level_words_are_left_out_of_the_title_search(self):
        self.assertEqual(O.phrases(["Junior Data Analyst", "data analyst", "Graduate Trainee"]), [{"data", "analyst"}, {"graduate", "trainee"}])

    def test_places(self):
        london, munich, eu = O.places(P)
        self.assertEqual((london["cities"], london["countries"]), (["london"], ["GB"]))
        self.assertIn("munchen", munich["cities"])
        self.assertTrue(eu["remote"] and "ES" in eu["countries"] and not eu["cities"])


class Titles(unittest.TestCase):
    def test_only_the_right_place_title_level_and_age(self):
        try:
            import duckdb
        except ImportError:
            self.skipTest("duckdb is not installed")
        new, old = TODAY.isoformat(), (TODAY - timedelta(days=60)).isoformat()
        rows = [("ok", "Data Analyst", "London, UK", "GB", False, new), ("canada", "Data Analyst", "London, Ontario", "CA", False, new),
                ("old", "Data Analyst", "London, UK", "GB", False, old), ("senior", "Senior Data Analyst", "London, UK", "GB", False, new),
                ("other", "Database Admin", "London, UK", "GB", False, new), ("umlaut", "Nurse (m/w/d)", "München", "DE", False, new),
                ("remote", "Data Analyst", "Porto", "PT", True, new), ("office", "Data Analyst", "Porto", "PT", False, new)]
        f = Path(tempfile.mkdtemp()) / "x.parquet"
        c = duckdb.connect()
        c.execute("""CREATE TABLE t(url VARCHAR, title VARCHAR, location VARCHAR, country_iso VARCHAR, is_remote BOOLEAN, posted_at VARCHAR, company VARCHAR
                  DEFAULT 'Acme', salary_min DOUBLE, salary_max DOUBLE, salary_currency VARCHAR, salary_period VARCHAR, employment_type VARCHAR)""")
        c.executemany("INSERT INTO t(url,title,location,country_iso,is_remote,posted_at) VALUES (?,?,?,?,?,?)", rows)
        c.execute(f"COPY t TO '{f.as_posix()}'")
        since = (TODAY - timedelta(days=30)).isoformat()
        with mock.patch.object(O, "BASE", f.as_posix() + "{:.0}"), mock.patch.object(O, "connect", duckdb.connect):
            got = O.titles("x", O.places(P), False, since, time.time() + 30)
        self.assertEqual({r["url"]: r["place"] for r in got}, {"ok": 0, "umlaut": 1, "remote": 2})

    def test_a_quote_in_a_place_cannot_break_the_query(self):
        self.assertEqual(O.lit("L'Aquila"), "'L''Aquila'")

    def test_places_share_the_limit_and_one_company_cannot_fill_it(self):
        rows = [row(f"a{i}", f"Analyst {i}") for i in range(20)] + [row(f"b{i}", "Analyst", f"Co {i}", place=1) for i in range(3)]
        got = [r["url"] for r in O.choose(rows, 2)]
        self.assertEqual((sum(u[0] == "a" for u in got), sum(u[0] == "b" for u in got)), (O.PER_COMPANY, 3))


class Reading(unittest.TestCase):
    def test_html_becomes_one_requirement_per_line(self):
        self.assertEqual(O.text_of("<h3>You</h3><ul><li><p>Python &amp; SQL</p></li><li>French</li></ul><script>x()</script>"), "You\n- Python & SQL\n- French")
        self.assertEqual(O.text_of("&lt;p&gt;Hi&lt;/p&gt;"), "Hi")

    def test_the_description_comes_from_the_page_data(self):
        page = '<script type="application/ld+json">{"@graph":[{"@type":"JobPosting","description":"<p>Do it</p>"}]}</script>'
        self.assertEqual(O.posting(page), "<p>Do it</p>")
        self.assertIsNone(O.posting("<html>closed</html>"))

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
        raw.write_text(json.dumps({"jobs": [{"title": "Data Analyst", "company": "Acmé"}, {"title": "Old", "company": "X", "source": "open"}]}), encoding="utf-8")
        O.add_open_jobs(d, {"jobs": [{"title": "Data analyst ", "company": "Acme", "source": "open"}, {"title": "Nurse", "company": "Acme", "source": "open"}],
                            "matched": 2, "unread": {}, "seconds": 1, "errors": []})
        self.assertEqual([j["title"] for j in json.loads(raw.read_text(encoding="utf-8"))["jobs"]], ["Data Analyst", "Nurse"])

    def test_a_dropped_connection_gets_one_more_try(self):
        with mock.patch.object(O, "titles", side_effect=[OSError("dropped"), ["job"]]) as t, mock.patch.object(O.time, "sleep"):
            self.assertEqual(O.titles_again("x", [], False, "", time.time() + 30), ["job"])
        with mock.patch.object(O, "titles", side_effect=OSError("dropped")) as t, self.assertRaises(OSError):
            O.titles_again("x", [], False, "", time.time() + 1)
        self.assertEqual(t.call_count, 1)  # no time left for another

    def test_slow_lists_leave_the_ads_their_own_time(self):
        with mock.patch.object(O, "LISTS", 0), mock.patch.object(O, "titles", side_effect=lambda s, *a: [row("https://a.co/" + s, "Data Analyst", s)]), \
                mock.patch.object(O, "read_all", return_value=({}, {})) as read:
            O._fetch(P)
        self.assertGreater(read.call_args[0][1] - time.time(), O.SECONDS - 5)

    def test_a_broken_source_never_stops_the_search(self):
        with mock.patch.object(O, "_fetch", side_effect=RuntimeError("down")):
            f = O.fetch(P)
        self.assertEqual((f["jobs"], len(f["errors"])), ([], 1))


if __name__ == "__main__":
    unittest.main()
