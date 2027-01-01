"""Only the places the person chose: the wrong jobs people really got (Vilnius, Manchester, ...) must stay out.

python tests/test_places_strict.py
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import places  # noqa: E402

from radar import llm, steps, web_jobs  # noqa: E402

CV = {"locations": [], "queries_core": ["x"], "queries_hubs": ["x"]}


def wanted(names, mode="any"):
    P = {**CV, "locations_suggested": []}
    steps.search_places(P, {"places": names, "mode": mode})
    return places.wanted(P)


def ok(w, loc, code=None, remote=False):
    return any(places.fits(x, loc, code, remote) for x in w)


FOUR = ["Madrid, Spain", "Barcelona, Spain", "Paris, France", "London, United Kingdom"]


class Strict(unittest.TestCase):
    def check(self, w, yes, no):
        for job in yes:
            self.assertTrue(ok(w, *job), job)
        for job in no:
            self.assertFalse(ok(w, *job), job)

    def test_jobs_tied_to_another_place_stay_out_even_when_remote(self):
        no = ["Vilnius; Kaunas|LT", "Krakow, Poland|PL", "Stockholm|SE", "Brussels, Belgium|BE", "Manchester|GB", "Leeds, England, gb|GB", "Nantes, France|FR"]
        no += ["Utrecht|NL", "Remote job|DE", "Mapbox UK|GB", "Málaga, Spain|ES", "Europe, France, Bretagne, Brest|FR", "Remote, Germany|", "Remote|"]
        self.check(wanted(FOUR), [], [(*x.split("|"), r) for x in no for r in (True, False)])

    def test_their_cities_and_suburbs(self):
        yes = [
            "Madrid, Comunidad de Madrid, Spain|ES",
            "MADRID|",
            "Barcelona, CT, es|ES",
            "Paris; London|FR",
            "Levallois-Perret, France|FR",
            "Leeds; London|GB",
        ]
        no = ["London, Ontario|CA", "London Road, Manchester|GB", "Paris, Texas, United States|", "Madrid, Colombia|CO", "Remote, UK|GB"]
        self.check(wanted(FOUR), [(*x.split("|"), False) for x in yes], [(*x.split("|"), False) for x in no])

    def test_remote_from_a_chosen_country_or_all_of_europe(self):
        yes = [
            "Remote, UK|GB",
            "United Kingdom (remote)|GB",
            "Remote - EMEA|",
            "Remote (Europe)|GB",
            "Poste à distance|FR",
            "Remote - UK, Spain, Ireland|IE",
            "ES|ES",
        ]
        self.check(wanted(FOUR), [(*x.split("|"), True) for x in yes], [])
        self.check(wanted(FOUR, "office"), [], [(*x.split("|"), True) for x in yes])

    def test_remote_only(self):
        self.check(wanted(["Madrid, Spain"], "remote"), [("Madrid", "ES", True), ("Spain", "ES", True)], [("Madrid", "ES", False), ("Sevilla", "ES", True)])

    def test_a_whole_country_takes_every_town_in_it(self):
        w = wanted(["Spain", "London, United Kingdom"])
        self.check(w, [("Sevilla", "ES", False), ("Vigo", "ES", True)], [("Manchester", "GB", True), ("Lisboa", "PT", True)])

    def test_answers_saved_by_an_older_version(self):
        old = [{"label": "Madrid", "linkedin": "Madrid, Spain", "country": "ES", "bucket": "es"}]
        old.append({"label": "Remote EU", "linkedin": "European Union", "whole": True, "country": "EU", "bucket": "remote"})
        w = places.wanted({"locations": old, "locations_suggested": []})
        self.check(w, [("Remote, Spain", "ES", True)], [("Vilnius", "LT", True), ("Germany", "DE", True), ("Bilbao", "ES", True)])

    def test_a_long_list_of_offices_shows_theirs_first(self):
        w = wanted(FOUR)
        self.assertEqual(places.tidy(w, "Leeds, UK; London, UK; Bristol, UK"), "London, UK (and 2 other places)")
        self.assertEqual(places.tidy(w, "Bilbao, Granada, Madrid & Valencia"), "Madrid (and 3 other places)")
        for same in ("Madrid, Spain", "Carrer de la Marina 16-18, 08005 Barcelona, Catalunya, ES", "Paris; London", "", None):
            self.assertEqual(places.tidy(w, same), same)


class WebPages(unittest.TestCase):
    def test_job_pages_are_read_by_the_small_model(self):
        P = {"locations": [{"label": "Madrid", "linkedin": "Madrid, Spain", "bucket": "es"}]}
        with mock.patch.object(llm, "ask_json", return_value={"jobs": []}) as ask:
            web_jobs.read_pages(P, [{"url": "https://a.co/1", "title": "Analyst", "markdown": "text"}])
        self.assertEqual(ask.call_args.kwargs["model"], llm.SMALL_MODEL)


class Models(unittest.TestCase):
    def test_the_jobs_are_picked_by_the_cheaper_model(self):
        example = Path(__file__).resolve().parent.parent / "people" / "example"
        with tempfile.TemporaryDirectory() as t:
            pdir = Path(t)
            (pdir / "data").mkdir()
            shutil.copy(example / "cv.pdf", pdir)
            for n in ("cv_base.json", "profile.json"):
                shutil.copy(example / "data" / n, pdir / "data")
            with mock.patch.object(llm, "ask_json", return_value={"picks": []}) as ask:
                steps.pick(pdir)
        self.assertEqual(ask.call_args.kwargs["model"], llm.PICK_MODEL)
        self.assertIn("sonnet", llm.PICK_MODEL)


if __name__ == "__main__":
    unittest.main()
