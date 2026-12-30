"""Accounts: nobody reaches another person's files, limits hold, and without accounts nothing changes. Nothing goes online.
Run: python tests/test_accounts.py"""

import http.client
import json
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
import switches  # noqa: E402

from radar import accounts, app  # noqa: E402

PW = "a long password"
PDF = b"%PDF-1.4 fake"


class Proc:
    """Stands in for a step: runs until told how it ended, so nothing is spent."""

    def __init__(self, *a, **k):
        self.stdout, self.code, self.over = iter(()), None, threading.Event()
        started.append(self)

    def poll(self):
        return self.code

    def wait(self):
        self.over.wait(10)
        return self.code

    def end(self, code):
        self.code = code
        self.over.set()

    returncode = property(poll)


started: list[Proc] = []


class Base(unittest.TestCase):
    env = {"RADAR_ACCOUNTS": "1"}

    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.people = Path(t.name) / "people"
        self.people.mkdir()
        started.clear()
        app.JOBS.clear()
        for m in (
            mock.patch.object(accounts, "DB", Path(t.name) / "accounts.db"),
            mock.patch.dict(accounts.SCRYPT, {"n": 2}),
            mock.patch.object(app, "PEOPLE", self.people),
            mock.patch.object(app.Handler, "log_message", lambda *a: None),
            mock.patch.object(app.subprocess, "Popen", Proc),
            mock.patch.dict("os.environ", {**self.env, "RADAR_PLAN": ""}),
        ):
            m.start()
            self.addCleanup(m.stop)
        self.srv = app.http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.addCleanup(lambda: [p.end(1) for p in started if p.code is None])

    def ask(self, path, body=None, cookie="", kind="application/json", **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        h = {**({"Cookie": f"other=1; radar_session={cookie}"} if cookie else {}), **({"Content-Type": kind} if body is not None else {}), **headers}
        c.request("GET" if body is None else "POST", path, body, h)
        r = c.getresponse()
        text = r.read().decode("utf-8", "replace")
        c.close()
        r.text = text
        return r

    def join(self, name):
        r = self.ask("/api/signup", {"email": f"{name}@example.com", "name": name, "password": PW, "code": accounts.new_link("invite")})
        self.assertEqual(r.status, 200, r.text)
        return re.search(r"radar_session=([^;]+)", r.headers["Set-Cookie"])[1]

    def person(self, name, slug):
        """Somebody with a CV and results, all of it marked SECRET."""
        cookie = self.join(name)
        accounts.give(slug, accounts.id_of(f"{name}@example.com"))
        d = self.people / slug
        for f in ("site", "data", "past/2026-12-01-100000"):
            (d / f).mkdir(parents=True)
        (d / "cv.pdf").write_bytes(PDF)
        (d / "site" / "cv.pdf").write_bytes(b"%PDF SECRET")
        (d / "site" / "index.html").write_text("x")
        page = json.dumps({"jobs": [{"id": "SECRET", "title": "SECRET"}], "top15": [{"id": "SECRET"}]})
        (d / "site" / "jobs.json").write_text(page)
        (d / "past/2026-12-01-100000/jobs.json").write_text(page)
        (d / "data" / "top15.json").write_text('[{"id":"SECRET"}]')
        (d / "data" / "profile.json").write_text('{"name":"SECRET"}')
        (d / "data" / "answers.json").write_text('{"roles":["SECRET"]}')
        (d / "data" / "tracker.json").write_text('{"SECRET":{"status":"applied"}}')
        return cookie


class Private(Base):
    def test_nobody_reaches_another_persons_files(self):
        ann, bob = self.person("ann", "ann-1"), self.person("bob", "bob-1")
        before = {f: f.read_bytes() for f in (self.people / "ann-1").rglob("*") if f.is_file()}
        gets = [
            "/p/ann-1/" + f
            for f in ("", "jobs.json", "cv.pdf", "jobs.json?x=1", "JOBS.JSON", "%6aobs.json", "past/2026-12-01-100000/", "past/2026-12-01-100000/jobs.json")
        ]
        gets += [
            "/p/%61nn-1/jobs.json",
            "/%70/ann-1/jobs.json",
            "/p/bob-1/../ann-1/jobs.json",
            "/p/bob-1/..%2f..%2fann-1/site/jobs.json",
            "/p/bob-1/%2e%2e/%2e%2e/ann-1/site/jobs.json",
        ]
        gets += [
            "//p/ann-1/jobs.json",
            "/p//ann-1/jobs.json",
            "/p/ANN-1/jobs.json",
            "/p/ann-1%20/jobs.json",
            "/p/ann-1./jobs.json",
            "/p/bob-1/..\\..\\ann-1\\site\\jobs.json",
            "/p/ann-1",
        ]
        gets += [f"/api/{a}/ann-1" for a in ("state", "tracker", "past")] + ["/api/state/%61nn-1", "/api/state/ann-1/"]
        posts = [f"/api/{a}/ann-1" for a in ("answers", "rerun", "retry", "tracker", "renew", "cv", "people", "email", "more", "own")]
        for cookie in (bob, "", "wrong"):
            for path in gets:
                r = self.ask(path, cookie=cookie)
                self.assertNotIn("SECRET", r.text, (path, cookie))
                self.assertIn(r.status, (301, 302, 400, 401, 404), path)
            for path in posts:
                for kind, body in (("application/json", b'{"id":"SECRET","roles":["x"],"remove":"SECRET"}'), ("application/pdf", PDF)):
                    r = self.ask(path, body, cookie, kind)
                    self.assertEqual(r.status, 404 if cookie == bob else 401, path)
                    self.assertNotIn("SECRET", r.text)
        self.assertEqual({f: f.read_bytes() for f in (self.people / "ann-1").rglob("*") if f.is_file()}, before)
        self.assertEqual(started, [])
        self.assertIn("SECRET", self.ask("/p/ann-1/jobs.json", cookie=ann).text)  # and the owner does reach them
        self.assertIn("SECRET", self.ask("/p/ann-1/cv.pdf", cookie=ann).text)
        self.assertEqual(self.ask("/p/ann-1/cv.pdf", cookie=ann).headers["Cache-Control"], "no-store")
        self.assertEqual([p["slug"] for p in json.loads(self.ask("/api/people", cookie=bob).text)["people"]], ["bob-1"])

    def test_people_made_without_accounts_belong_to_nobody(self):
        ann = self.join("ann")
        (self.people / "old" / "site").mkdir(parents=True)
        (self.people / "old" / "site" / "jobs.json").write_text('{"jobs":["SECRET"]}')
        self.assertEqual(self.ask("/p/old/jobs.json", cookie=ann).status, 404)
        accounts.give("old", accounts.id_of("ann@example.com"))
        self.assertIn("SECRET", self.ask("/p/old/jobs.json", cookie=ann).text)

    def test_two_people_with_the_same_name_get_their_own_folder(self):
        slugs = [json.loads(self.ask("/api/upload?name=Alex", PDF, self.join(n), "application/pdf").text)["slug"] for n in ("ann", "bob")]
        self.assertNotEqual(*slugs)
        for s in slugs:
            self.assertRegex(s, r"^alex-[0-9a-f]{10}$")

    def test_what_is_open_without_signing_in(self):
        for path in ("/", "/signin", "/join?code=x", "/reset", "/api/account"):
            self.assertEqual(self.ask(path).status, 200, path)
        r = self.ask("/start?p=ann-1&edit=1")
        self.assertEqual((r.status, r.headers["Location"]), (302, "/signin?next=%2Fstart%3Fp%3Dann-1%26edit%3D1"))
        for path in ("/app.html", "/account", "/?p=x", "/private/accounts.db", "/shared/companies.json"):
            self.assertEqual(self.ask(path).status, 302, path)
        for path in ("/api/people", "/api/setup", "/api/suggest", "/api/anything"):
            self.assertEqual(self.ask(path).status, 401, path)
        self.assertEqual(self.ask("/api/upload?name=x", PDF, kind="application/pdf").status, 401)
        self.assertEqual(list(self.people.iterdir()), [])

    def test_other_websites_cant_act_for_a_person(self):
        ann = self.person("ann", "ann-1")
        for origin in ("https://evil.example", "null", "http://127.0.0.1:1"):
            self.assertEqual(self.ask("/api/retry/ann-1", b"{}", ann, Origin=origin).status, 403)
        same = f"http://127.0.0.1:{self.srv.server_port}"
        self.assertEqual(self.ask("/api/tracker/ann-1", b"{}", ann, Origin=same).status, 200)
        self.assertEqual(self.ask("/api/signin", b"{}", kind="text/plain").status, 400)


class SigningIn(Base):
    def test_joining_needs_an_unused_invitation(self):
        code = accounts.new_link("invite")
        me = {"email": "Ann@Example.com ", "name": "Ann", "password": PW}
        self.assertEqual(self.ask("/api/signup", me).status, 400)
        self.assertEqual(self.ask("/api/signup", {**me, "password": "short", "code": code}).status, 400)
        self.assertEqual(self.ask("/api/signup", {**me, "code": accounts.new_link("reset")}).status, 400)
        r = self.ask("/api/signup", {**me, "code": code})  # the failed tries didn't use it up
        self.assertEqual(r.status, 200)
        for part in ("HttpOnly", "SameSite=Lax", "Path=/"):
            self.assertIn(part, r.headers["Set-Cookie"])
        self.assertEqual(self.ask("/api/signup", {**me, "email": "b@example.com", "code": code}).status, 400)
        with mock.patch.object(accounts, "INVITE", -1):
            late = accounts.new_link("invite", lasts=-1)
        self.assertEqual(self.ask("/api/signup", {**me, "email": "b@example.com", "code": late}).status, 400)

    def test_one_invitation_makes_one_account_even_at_the_same_time(self):
        code = accounts.new_link("invite")
        with ThreadPoolExecutor(6) as pool:
            got = [
                r.status
                for r in pool.map(lambda i: self.ask("/api/signup", {"email": f"p{i}@example.com", "name": "P", "password": PW, "code": code}), range(6))
            ]
        self.assertEqual(sorted(got), [200, 400, 400, 400, 400, 400])

    def test_signing_in_and_out(self):
        first = self.join("ann")
        r = self.ask("/api/signin", {"email": "ANN@example.com", "password": PW})
        second = re.search(r"radar_session=([^;]+)", r.headers["Set-Cookie"])[1]
        wrong, unknown = (self.ask("/api/signin", {"email": e, "password": "not the password"}) for e in ("ann@example.com", "x@example.com"))
        self.assertEqual((wrong.status, wrong.text), (unknown.status, unknown.text))  # doesn't say who has an account
        self.ask("/api/signout", b"{}", first)
        self.assertEqual([self.ask("/api/people", cookie=c).status for c in (first, second)], [401, 200])
        with sqlite3.connect(accounts.DB) as c:
            c.execute("update sessions set expires=1")
        self.assertEqual(self.ask("/api/people", cookie=second).status, 401)

    def test_guessing_is_slowed_down(self):
        self.join("ann")
        for _ in range(10):
            self.ask("/api/signin", {"email": "ann@example.com", "password": "guess guess"})
        self.assertIn("Too many", self.ask("/api/signin", {"email": "ann@example.com", "password": PW}).text)

    def test_a_new_password_signs_out_the_others(self):
        ann, bob = self.join("ann"), self.join("bob")
        self.assertEqual(self.ask("/api/password", {"old": "wrong", "password": "another long one"}, ann).status, 400)
        r = self.ask("/api/password", {"old": PW, "password": "another long one"}, ann)
        new = re.search(r"radar_session=([^;]+)", r.headers["Set-Cookie"])[1]
        self.assertEqual([self.ask("/api/people", cookie=c).status for c in (ann, new, bob)], [401, 200, 200])
        code = accounts.reset_link("ann@example.com")
        self.assertEqual([self.ask("/api/reset", {"code": code, "password": "a third long one"}).status for _ in range(2)], [200, 400])
        self.assertEqual(self.ask("/api/signin", {"email": "ann@example.com", "password": "a third long one"}).status, 200)

    def test_nothing_that_opens_an_account_is_stored(self):
        cookie, code = self.join("ann"), accounts.new_link("invite")
        data = b"".join(p.read_bytes() for p in accounts.DB.parent.glob("accounts.db*"))
        for secret in (cookie, code, PW):
            self.assertNotIn(secret.encode(), data)

    def test_closing_an_account_deletes_only_their_files(self):
        ann, bob = self.person("ann", "ann-1"), self.person("bob", "bob-1")
        self.assertEqual(self.ask("/api/close", {"password": "wrong"}, ann).status, 400)
        app.JOBS["ann-1"] = {"proc": mock.Mock(poll=lambda: None), "kind": "run", "lines": [], "started": 0}
        self.assertEqual(self.ask("/api/close", {"password": PW}, ann).status, 400)  # not while a search runs
        self.assertTrue((self.people / "ann-1" / "cv.pdf").exists())
        app.JOBS.clear()
        self.assertEqual(self.ask("/api/close", {"password": PW}, ann).status, 200)
        self.assertEqual([p.name for p in self.people.iterdir()], ["bob-1"])
        self.assertEqual([self.ask("/api/people", cookie=c).status for c in (ann, bob)], [401, 200])


class Limits(Base):
    env = {"RADAR_ACCOUNTS": "1", "RADAR_LIMIT_SEARCHES": "2", "RADAR_LIMIT_CVS": "2", "RADAR_LIMIT_JOBS": "1", "RADAR_LIMIT_ALL": "3"}

    def uid(self, name):
        return accounts.id_of(f"{name}@example.com")

    def search(self, slug, cookie, code=0):
        r = self.ask(f"/api/retry/{slug}", b"{}", cookie)
        if r.status == 200:
            started[-1].end(code)
            end = time.time() + 5
            while (app.read_json(app.state_path(slug)) or {}).get("stage") == "running" and time.time() < end:
                time.sleep(0.01)
        return r

    def test_searches_run_out_and_failed_ones_are_given_back(self):
        ann = self.person("ann", "ann-1")
        self.assertEqual(self.search("ann-1", ann, code=1).status, 200)
        self.assertEqual(accounts.left(self.uid("ann"))["run"]["left"], 2)
        for left in (1, 0):
            self.assertEqual(self.search("ann-1", ann).status, 200)
            self.assertEqual(accounts.left(self.uid("ann"))["run"]["left"], left)
        n = len(started)
        r = self.search("ann-1", ann)
        self.assertEqual((r.status, len(started)), (400, n))
        self.assertRegex(r.text, r"You've used your 2 searches for this week\. The next one opens on \w+ \d+ \w+\.")
        self.assertEqual(self.ask("/api/answers/ann-1", {"roles": ["Other"]}, ann).status, 400)
        self.assertIn("SECRET", (self.people / "ann-1" / "data" / "answers.json").read_text())  # their answers weren't replaced
        with sqlite3.connect(accounts.DB) as c:
            c.execute("update usage set at=at-?", (accounts.WEEK,))
        self.assertEqual(self.search("ann-1", ann).status, 200)

    def test_failing_again_and_again_ends_too(self):
        ann = self.person("ann", "ann-1")
        with mock.patch.dict("os.environ", {"RADAR_LIMIT_ALL": "99"}):
            self.assertEqual([self.search("ann-1", ann, code=1).status for _ in range(8)], [200] * 6 + [400] * 2)

    def test_everyone_together_has_a_daily_limit(self):
        ann, bob = self.person("ann", "ann-1"), self.person("bob", "bob-1")
        got = [self.search(s, c).status for s, c in (("ann-1", ann), ("ann-1", ann), ("bob-1", bob), ("bob-1", bob))]
        self.assertEqual(got, [200, 200, 200, 400])

    def test_two_requests_cant_take_the_last_one(self):
        self.person("ann", "ann-1")
        accounts.spend("ann-1", "run")

        def take(_):
            try:
                return bool(accounts.spend("ann-1", "run"))
            except accounts.Limit:
                return False

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(take, range(8))), 1)

    def test_cv_uploads_and_added_jobs(self):
        ann = self.person("ann", "ann-1")
        self.assertEqual([self.ask("/api/upload?name=A", PDF, ann, "application/pdf").status for _ in range(3)], [200, 200, 400])
        self.assertEqual(len(list(self.people.iterdir())), 3)  # nothing saved for the refused one
        job = {"title": "Analyst", "company": "Co", "text": "We are looking for an analyst. " * 20}
        with mock.patch.object(app, "one_step", side_effect=ValueError("no")):
            self.assertEqual(self.ask("/api/own/ann-1", job, ann).status, 400)
        with mock.patch.object(app, "one_step"):
            self.assertEqual([self.ask("/api/own/ann-1", job, ann).status for _ in range(2)], [200, 400])


class Rules(Base):
    def test_linkedin_and_contacts_stay_off(self):
        with mock.patch.dict("os.environ", {"RADAR_LINKEDIN": "1", "RADAR_CONTACTS": "1"}):
            self.assertEqual((switches.linkedin(), switches.contacts()), (False, False))
        with mock.patch.dict("os.environ", {"RADAR_LINKEDIN": "1", "RADAR_CONTACTS": "1", "RADAR_ACCOUNTS": ""}):
            self.assertEqual((switches.linkedin(), switches.contacts()), (True, True))

    def test_messages_for_whoever_runs_it_arent_shown(self):
        self.person("ann", "ann-1")
        for inside in ("Claude API sign-in failed. Run `ant auth login` or set ANTHROPIC_API_KEY in .env.", "build.py failed (exit 1).", "KeyError: 'x'"):
            app.set_state("ann-1", stage="error", error=inside)
            self.assertIn("on our side", app.person_view("ann-1")["state"]["error"])
        app.set_state("ann-1", stage="error", error="You've used your 2 searches for this week.", limit=True)
        self.assertIn("used your 2", app.person_view("ann-1")["state"]["error"])


class WithoutAccounts(Base):
    env = {"RADAR_ACCOUNTS": ""}

    def test_it_works_as_before(self):
        d = self.people / "ann" / "site"
        d.mkdir(parents=True)
        (d / "jobs.json").write_text('{"jobs":[]}')
        self.assertEqual(self.ask("/p/ann/jobs.json").status, 200)
        self.assertEqual(json.loads(self.ask("/api/upload?name=Alex", PDF, kind="application/pdf").text), {"slug": "alex"})
        self.assertEqual(json.loads(self.ask("/api/account").text), {"accounts": False, "user": None})
        self.assertEqual(self.ask("/signin").headers["Location"], "/start")
        self.assertFalse(accounts.DB.exists())


if __name__ == "__main__":
    unittest.main()
