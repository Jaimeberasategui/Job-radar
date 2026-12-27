"""Earlier searches are kept, listed and shown. No network, no Claude: python tests/test_past.py"""

import contextlib
import http.client
import io
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
argv, sys.argv = sys.argv, [sys.argv[0], "--person", "example"]  # cv_render reads whose folder to use on import
import cv_render  # noqa: E402
import past  # noqa: E402

sys.argv = argv
from radar import app  # noqa: E402

NAMED = "CV Zed - Acme - Analyst.pdf"


def results(d, updated="2026-12-24T12:06:00+00:00", company="Acme", cv=b"%PDF sent to Acme"):
    for sub in ("data", "site/cv", "site/logos", "site/geo", "output/cv"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    named = d / "output" / "cv" / NAMED
    named.write_bytes(cv)
    (d / "output/cv/CV Zed - standard.pdf").write_bytes(b"%PDF own")
    (d / "site/cv/spain-1.pdf").write_bytes(cv)
    (d / "site/cv/base.pdf").write_bytes(b"%PDF own")
    (d / "site/logos/acme.png").write_bytes(b"logo")
    (d / "site/geo/europe.json").write_text("{}", encoding="utf-8")
    top = [{"id": "j1", "company": company, "title": "Analyst", "cv": "cv/spain-1.pdf", "pdf": str(named)}]
    (d / "site/jobs.json").write_text(json.dumps({"updated": updated, "jobs": [{"id": "j1"}], "top15": top}), encoding="utf-8")


class Keeping(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()) / "zed"
        results(self.d)

    def test_picks_cvs_and_logos_are_kept(self):
        k = past.keep(self.d)
        self.assertEqual((k / "cvs" / NAMED).read_bytes(), b"%PDF sent to Acme")
        self.assertEqual((k / "cvs/CV Zed - standard.pdf").read_bytes(), b"%PDF own")
        self.assertTrue(all((k / f).is_file() for f in ("jobs.json", "cv/spain-1.pdf", "cv/base.pdf", "logos/acme.png")))
        self.assertEqual([p["company"] for p in past.searches(self.d)[0]["picks"]], ["Acme"])

    def test_a_kept_search_is_never_overwritten(self):
        k = past.keep(self.d)
        results(self.d, cv=b"%PDF printed again from a newer CV")  # same search, other CVs: what a CV update does
        self.assertIsNone(past.keep(self.d))
        self.assertEqual((k / "cvs" / NAMED).read_bytes(), b"%PDF sent to Acme")

    def test_newest_first_and_half_made_copies_are_ignored(self):
        past.keep(self.d)
        results(self.d, updated="2026-12-26T09:00:00+00:00", company="Later")
        past.keep(self.d)
        (self.d / "past" / "tmp-2026-12-27-090000").mkdir()
        self.assertEqual([s["picks"][0]["company"] for s in past.searches(self.d)], ["Later", "Acme"])

    def test_nothing_to_keep_the_first_time(self):
        self.assertIsNone(past.keep(Path(tempfile.mkdtemp())))
        self.assertEqual(past.searches(Path(tempfile.mkdtemp())), [])


class Printing(unittest.TestCase):
    """The one place that deletes old CVs."""

    def render(self, **more):
        d = Path(tempfile.mkdtemp()) / "zed"
        results(d)
        (d / "cv.pdf").write_bytes(b"%PDF new")
        (d / "data/cv_base.json").write_text('{"name": "Zed"}', encoding="utf-8")
        (d / "data/top15.json").write_text("[]", encoding="utf-8")
        with (
            mock.patch.multiple(cv_render, PDIR=d, DATA=d / "data", CVDIR=d / "site/cv", PDFDIR=d / "output/cv", EDGE=None),
            mock.patch.object(sys, "argv", ["x"]),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.ExitStack() as s,
        ):
            for k, v in more.items():
                s.enter_context(mock.patch.object(past, k, v))
            cv_render.main()
        return d

    def test_old_cvs_are_kept_before_they_are_deleted(self):
        d = self.render()
        self.assertFalse((d / "output/cv" / NAMED).exists())
        self.assertEqual(next(d.glob("past/*/cvs/*Acme*")).read_bytes(), b"%PDF sent to Acme")

    def test_if_they_cannot_be_kept_the_pdfs_stay_where_they_are(self):
        d = self.render(keep=mock.Mock(side_effect=OSError("disk full")))
        self.assertTrue((d / "output/cv" / NAMED).exists())


class Showing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = Path(tempfile.mkdtemp())
        results(tmp / "zed")
        cls.id = past.keep(tmp / "zed").name
        results(tmp / "zed", updated="2026-12-26T09:00:00+00:00", company="Later", cv=b"%PDF later")
        cls.patches = [mock.patch.object(app, "PEOPLE", tmp), mock.patch.object(app.Handler, "log_message", lambda *a: None)]
        for p in cls.patches:
            p.start()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        for p in cls.patches:
            p.stop()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        c.request("GET", path)
        r = c.getresponse()
        return r.status, r.read(), r.getheader("Location")

    def test_an_earlier_search_shows_its_own_jobs_and_cvs(self):
        at = f"/p/zed/past/{self.id}/"
        self.assertIn(b"Your last searches", self.get(at)[1])
        self.assertIn(b"Acme", self.get(at + "jobs.json")[1])
        self.assertEqual(self.get(at + "cv/spain-1.pdf")[1], b"%PDF sent to Acme")
        self.assertEqual(self.get("/p/zed/cv/spain-1.pdf")[1], b"%PDF later")
        self.assertEqual((self.get(at + "geo/europe.json")[0], self.get(at[:-1])[2]), (200, at))
        listed = json.loads(self.get("/api/past/zed")[1])
        self.assertEqual(([s["id"] for s in listed["past"]], listed["latest"]["picks"][0]["company"]), ([self.id], "Later"))

    def test_nothing_else_can_be_read_through_it(self):
        for p in (
            f"/p/zed/past/{self.id}/../../data/x",
            f"/p/zed/past/{self.id}/%2e%2e/%2e%2e/output/cv/{NAMED.replace(' ', '%20')}",
            f"/p/zed/past/{self.id}/geo/../../output/cv/{NAMED.replace(' ', '%20')}",
            "/p/zed/past/2020-01-01-000000/",
            "/p/zed/past/info.json",
            "/api/past/nobody",
        ):
            self.assertEqual(self.get(p)[0], 404, p)


if __name__ == "__main__":
    unittest.main()
