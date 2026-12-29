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

    def test_a_city_never_brings_in_the_rest_of_its_country(self):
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
        self.assertEqual([j["url"] for j in found["jobs"]], ["city"])
        self.assertEqual((found["matched"], found["listed"]), (1, 3))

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


class DatasetText(unittest.TestCase):
    """EURES and Bizneo: the text comes from the dataset, a few blocks at a time. A small local file stands in for it."""

    def setUp(self):
        import duckdb

        self.dir = Path(tempfile.mkdtemp())
        f = (self.dir / "eures.parquet").as_posix()
        # 3 blocks of 2048 ads
        sql = "SELECT 'https://e/' || i AS url, 'Ad text ' || i AS description, 'T' || (i // 2) AS title, CASE WHEN i % 4 > 1 THEN 'Co' END AS company"
        duckdb.connect().execute(f"COPY ({sql}, 'X' AS location, NULL::VARCHAR AS posted_at FROM range(6144) t(i)) TO '{f}' (ROW_GROUP_SIZE 2048)")
        for p in (
            mock.patch.object(O.job_list, "BASE", (self.dir / "{}.parquet").as_posix()),
            mock.patch.object(O.job_list, "connect", duckdb.connect),
        ):
            p.start()
            self.addCleanup(p.stop)

    def ads(self, *numbers, **k):
        return [row(f"https://e/{i}", f"Analyst {i}", f"Co {i}", ats="eures", **k) for i in numbers]

    def test_the_text_belongs_to_the_ad(self):
        rows, errors = O.list_text.plan(self.ads(5, 2100, 6000))
        self.assertEqual(([r["block"] for r in rows], errors), ([0, 1, 2], []))
        self.assertEqual(O.list_text.texts(rows, time.time() + 20), {f"https://e/{i}": f"Ad text {i}" for i in (5, 2100, 6000)})

    def test_a_replaced_file_never_gives_an_ad_someone_elses_text(self):
        rows, _ = O.list_text.plan(self.ads(5))
        rows[0]["row"] += 1
        self.assertEqual(O.list_text.texts(rows, time.time() + 20), {})

    def test_an_ad_that_left_the_list_is_closed(self):
        rows, _ = O.list_text.plan([*self.ads(5, 99999), row("https://a.co/1", "Clerk")])
        self.assertEqual([r["url"] for r in rows], ["https://e/5", "https://a.co/1"])

    def test_far_ads_wait_and_none_is_lost(self):
        with mock.patch.object(O.list_text, "BUDGET", 0):
            rows, _ = O.list_text.plan(self.ads(1, 2, 2100, 6000))
            now, wait = O.split(O.choose(rows, 1), 800)
            self.assertEqual(sorted(r["url"] for r in now), ["https://e/1", "https://e/2"])
            again, _ = O.list_text.plan(wait)
            self.assertEqual((len(wait), len(O.split(O.choose(again, 1), 800)[0])), (2, 1))

    def test_every_place_gets_a_block(self):
        rows = [{"place": 0, "ats": "eures", "block": b, "mb": 8} for b in (1, 1, 2, 2, 3)] + [{"place": 1, "ats": "adp", "block": 1, "mb": 8}]
        self.assertEqual(O.list_text.best_blocks(rows, 16), {("eures", 1), ("adp", 1)})
        self.assertEqual(len(O.list_text.best_blocks(rows, 0)), 1)

    def test_every_source_name_survives_the_trip_through_its_file_name(self):
        import duckdb

        for s in O.job_list.SOURCES:
            f = Path(tempfile.gettempdir()) / f"{s}.parquet"
            self.assertEqual(duckdb.execute(r"SELECT regexp_extract($1, '([a-z0-9_]+)[.]parquet$', 1)", [f.as_posix()]).fetchall(), [(s,)])
        self.assertEqual(len(set(O.job_list.SOURCES)), len(O.job_list.SOURCES))

    def test_when_the_dataset_is_down_the_other_sources_go_on(self):
        with mock.patch.object(O.list_text, "locate", side_effect=OSError("down")):
            rows, errors = O.list_text.plan([*self.ads(5), row("https://a.co/1", "Clerk")])
        self.assertEqual(([r["url"] for r in rows], len(errors)), (["https://a.co/1"], 1))

    def test_ads_without_an_employer_and_repeats_are_not_kept(self):
        import duckdb

        with (
            mock.patch.object(O.job_list, "FOLDER", self.dir / "copy"),
            mock.patch.object(O.job_list, "COLUMNS", "url, title, company, location, posted_at"),
        ):
            (self.dir / "copy").mkdir()
            O.job_list.copy("eures", time.time() + 20)
            got = duckdb.connect().execute(f"SELECT count(*), count(company) FROM '{O.job_list.path_of('eures').as_posix()}'").fetchall()
        self.assertEqual(got, [(1536, 1536)])

    def test_a_city_also_matches_the_area_eures_gives(self):
        who = {**P, "locations": [{"label": "Lyon", "linkedin": "Lyon, France", "queries": "core", "bucket": "europe", "country": "FR"}]}
        rows = [
            ("lyon", "Data Analyst", "Rhône, Auvergne-Rhône-Alpes, France", "FR", False),
            ("annecy", "Data Analyst", "Haute-Savoie, Auvergne-Rhône-Alpes, France", "FR", False),
            ("marseille", "Data Analyst", "Bouches-du-Rhône, Provence-Alpes-Côte d’Azur, France", "FR", False),
        ]
        self.assertEqual([r["url"] for r in O.titles(who, O.places(who), [job_file(rows)])], ["lyon"])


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
        wait = [row(f"u{i}", "Data Analyst", f"Co {i}", region="London", bucket="home", country_iso="GB") for i in range(5)]
        wait.append(row("far", "Data Analyst", "Far", region="Remote EU", bucket="remote", location="Leeds", country_iso="GB"))  # from an older version
        (d / "data" / "waiting.json").write_text(json.dumps(wait), encoding="utf-8")
        (d / "data" / "profile.json").write_text(json.dumps(P | {"locations": P["locations"][:1]}), encoding="utf-8")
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
