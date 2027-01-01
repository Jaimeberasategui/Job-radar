"""Accounts: nobody reaches another person's files, limits hold, and without accounts nothing changes. Nothing goes online.
Run: python tests/test_accounts.py

That uses a stand-in for Amplify. To run the same tests against the real thing, which also tests migrations/, start a local backend in
an empty folder of its own (amplify.jsonc and migrations/ copied there, then `aws amplifygen3 local run`), because its data is
deleted, and set RADAR_TEST_AMPLIFY=http://localhost:3001."""

import hashlib
import http.client
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import quote, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine"), str(ROOT / "tests")]
import switches  # noqa: E402
from amplify_stand_in import StandIn  # noqa: E402

from radar import accounts, app, files  # noqa: E402

PW = "a long password"
REAL = os.environ.get("RADAR_TEST_AMPLIFY", "")
MAIL = os.environ.get("RADAR_TEST_MAIL", "http://localhost:8025")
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
            mock.patch.object(accounts, "FRESH", 0),  # what changed counts at once
            mock.patch.object(app, "PEOPLE", self.people),
            mock.patch.object(app.Handler, "log_message", lambda *a: None),
            mock.patch.object(app.subprocess, "Popen", Proc),
            mock.patch.dict("os.environ", {**self.env, "RADAR_PLAN": "", "AMPLIFY_BACKEND_URL": self.backend(), "AMPLIFY_BACKEND_PUBLISHABLE_KEY": ""}),
        ):
            m.start()
            self.addCleanup(m.stop)
        accounts.SEEN.clear()
        if REAL and self.env["RADAR_ACCOUNTS"]:
            self.empty()
        self.srv = app.http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.addCleanup(lambda: [p.end(1) for p in started if p.code is None])

    def backend(self):
        if REAL:
            return REAL
        self.fake = StandIn()
        self.addCleanup(self.fake.close)
        return self.fake.url

    def empty(self):
        """Delete what earlier tests left. Only ever on this computer, and only if nobody but these tests used it."""
        users = accounts.users()
        assert urlparse(REAL).hostname in ("localhost", "127.0.0.1") and all(u["email"].endswith("@example.com") for u in users), "this backend has real data"
        for u in users:
            self.server("POST", "/auth/admin/remove-user", {"userId": u["id"]})
        for old in ("usage?id=gt.0", "tries?who=like.*", "invites?code=like.*", "settings?name=like.*"):
            self.server("DELETE", "/rest/" + old)

    def server(self, method, path, data=None):
        return accounts.ask(method, path, data, server=True)[0]

    def uid(self, name):
        return accounts.id_of(f"{name}@example.com")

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
        r = self.ask("/api/signup", {"email": f"{name}@example.com", "name": name, "password": PW, "code": accounts.new_invite()})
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


class Database(Base):
    """What the database itself allows, for somebody who gets hold of its address and public key and skips the app."""

    def direct(self, method, path, data=None, token=None):
        try:
            return accounts.ask(method, path, data, token=token)[0] or []
        except accounts.Refused as e:
            return e.status

    def test_a_person_reads_only_their_own_list(self):
        ann, _ = self.person("ann", "ann-1"), self.person("bob", "bob-1")
        accounts.begin("ann-1", "run")
        token = accounts.ask("GET", "/auth/token", session=ann)[0]["token"]
        self.assertEqual([r["slug"] for r in self.direct("GET", "/rest/searches?select=slug,owner_id", token=token)], ["ann-1"])
        self.assertEqual(self.direct("GET", "/rest/searches?select=slug&slug=eq.bob-1", token=token), [])
        self.assertIn(self.direct("GET", "/rest/searches?select=slug"), (401, 403))
        everything = {"p_owner": self.uid("ann"), "p_slug": None, "p_kind": "run", "p_of": 99, "p_all": 99, "p_take": True}
        for who in (token, None):
            for t in ("usage", "invites", "tries"):
                self.assertIn(self.direct("GET", "/rest/" + t, token=who), (401, 403), t)
            for what, data in (
                ("searches", {"slug": "mine", "owner_id": self.uid("ann")}),
                ("invites", {"code": "x", "expires": "2099-01-01"}),
                ("rpc/radar_spend", everything),
                ("rpc/radar_left", {"p_owner": self.uid("bob"), "p_kind": "run", "p_of": 3}),
                ("rpc/radar_try", {"p_email": "x", "p_address": "y"}),
            ):
                self.assertIn(self.direct("POST", "/rest/" + what, data, who), (401, 403), what)
            self.assertIn(self.direct("PATCH", "/rest/searches?slug=eq.bob-1", {"owner_id": self.uid("ann")}, who), (401, 403))
            self.assertIn(self.direct("DELETE", "/rest/searches?slug=eq.bob-1", token=who), (401, 403))

    def test_nobody_makes_an_account_without_the_app(self):
        with self.assertRaises(accounts.Refused):
            accounts.ask("POST", "/auth/sign-up/email", {"email": "x@example.com", "password": PW, "name": "x"})
        with self.assertRaises(accounts.Refused):
            accounts.ask("POST", "/auth/admin/create-user", {"email": "x@example.com", "password": PW, "name": "x"})
        self.assertEqual(accounts.users(), [])


class SigningIn(Base):
    def test_joining_needs_an_unused_invitation(self):
        code = accounts.new_invite()
        me = {"email": "Ann@Example.com ", "name": "Ann", "password": PW}
        self.assertEqual(self.ask("/api/signup", me).status, 400)
        self.assertEqual(self.ask("/api/signup", {**me, "password": "short", "code": code}).status, 400)
        self.assertEqual(self.ask("/api/signup", {**me, "code": "made up"}).status, 400)
        r = self.ask("/api/signup", {**me, "code": code})  # the failed tries didn't use it up
        self.assertEqual(r.status, 200)
        for part in ("HttpOnly", "SameSite=Lax", "Path=/"):
            self.assertIn(part, r.headers["Set-Cookie"])
        self.assertEqual(self.ask("/api/signup", {**me, "email": "b@example.com", "code": code}).status, 400)
        late = accounts.new_invite(lasts=-60)
        self.assertEqual(self.ask("/api/signup", {**me, "email": "b@example.com", "code": late}).status, 400)
        again = accounts.new_invite()
        r = self.ask("/api/signup", {**me, "code": again})  # somebody who has an account: said so, and the invitation is still good
        self.assertIn("already an account", r.text)
        self.assertEqual(self.ask("/api/signup", {**me, "email": "b@example.com", "code": again}).status, 200)

    def test_one_invitation_makes_one_account_even_at_the_same_time(self):
        code = accounts.new_invite()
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
        self.server("POST", "/auth/admin/revoke-user-sessions", {"userId": self.uid("ann")})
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

    def test_a_forgotten_password(self):
        name = f"ann{time.time_ns()}"  # Amplify holds back a second email to the same address for a while
        ann = self.join(name)
        known, unknown = (self.ask("/api/forgot", {"email": e}) for e in (f"{name}@example.com", "nobody@example.com"))
        self.assertEqual((known.status, known.text), (unknown.status, unknown.text))  # doesn't say who has an account
        code = self.emailed(f"{name}@example.com")
        self.assertEqual(self.ask("/api/reset", {"code": "made up", "password": "a third long one"}).status, 400)
        self.assertEqual([self.ask("/api/reset", {"code": code, "password": "a third long one"}).status for _ in range(2)], [200, 400])
        self.assertEqual(self.ask("/api/people", cookie=ann).status, 401)
        self.assertEqual(self.ask("/api/signin", {"email": f"{name}@example.com", "password": PW}).status, 400)
        self.assertEqual(self.ask("/api/signin", {"email": f"{name}@example.com", "password": "a third long one"}).status, 200)

    def emailed(self, email):
        """The code in the link of the last email to this address."""
        if not REAL:
            return self.fake.mail[email]
        for _ in range(50):
            with urllib.request.urlopen(f"{MAIL}/api/v1/search?query={quote('to:' + email)}") as r:
                found = json.loads(r.read())["messages"]
            if found:
                with urllib.request.urlopen(f"{MAIL}/api/v1/message/{found[0]['ID']}") as r:
                    text = json.loads(r.read())["Text"]
                link = re.search(r"https?://\S+reset-password\S+", text)
                self.assertTrue(link, text)
                return re.search(r"reset-password/([^?/\s]+)|[?&]token=([^&\s]+)", link[0]).group(1) or re.search(r"[?&]token=([^&\s]+)", link[0])[1]
            time.sleep(0.1)
        self.fail("no email")

    def test_an_invitation_is_not_stored(self):
        code = accounts.new_invite()
        self.assertNotIn(code, json.dumps(self.server("GET", "/rest/invites")))

    def test_amplify_not_answering_lets_nobody_in(self):
        ann = self.person("ann", "ann-1")
        with mock.patch.dict("os.environ", {"AMPLIFY_BACKEND_URL": "http://127.0.0.1:9"}):
            for path in ("/api/people", "/p/ann-1/jobs.json", "/start"):
                r = self.ask(path, cookie=ann)
                self.assertEqual(r.status, 503, path)
                self.assertNotIn("SECRET", r.text)
            self.assertEqual(self.ask("/", cookie=ann).status, 200)
            r = self.ask("/api/signin", {"email": "ann@example.com", "password": PW})
            self.assertEqual((r.status, "isn't available" in r.text), (503, True))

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

    def search(self, slug, cookie, code=0):
        r = self.ask(f"/api/retry/{slug}", b"{}", cookie)
        if r.status == 200:
            started[-1].end(code)
            end = time.time() + 5
            while (app.read_json(app.state_path(slug)) or {}).get("stage") == "running" and time.time() < end:
                time.sleep(0.01)
            while accounts.going(accounts.jobs(slug)[0]) and time.time() < end:  # noted a moment after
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
        self.server("PATCH", "/rest/usage?id=gt.0", {"at": "2026-01-01T00:00:00Z"})  # as if a week had gone by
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
        accounts.end(accounts.begin("ann-1", "run"), True)

        def take(_):
            try:
                return bool(accounts.begin("ann-1", "run"))
            except accounts.AccountError:
                return False

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(take, range(8))), 1)

    def test_cv_uploads_and_added_jobs(self):
        ann = self.person("ann", "ann-1")
        self.assertEqual([self.ask("/api/upload?name=A", PDF, ann, "application/pdf").status for _ in range(3)], [200, 200, 400])
        self.assertEqual(len(list(self.people.iterdir())), 3)  # nothing saved for the refused one
        job = {"title": "Analyst", "company": "Co", "text": "We are looking for an analyst. " * 20}
        with mock.patch.object(app, "step", side_effect=ValueError("no")):
            self.assertEqual(self.ask("/api/own/ann-1", job, ann).status, 400)
        with mock.patch.object(app, "step"):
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
            self.assertTrue(app.person_view("ann-1")["state"]["ours"])  # the page must not blame their CV
        app.set_state("ann-1", stage="error", error="You've used your 2 searches for this week.", limit=True)
        self.assertIn("used your 2", app.person_view("ann-1")["state"]["error"])
        app.set_state("ann-1", stage="error", failed="init", limit=False, error="This PDF has no text in it.")
        self.assertNotIn("ours", app.person_view("ann-1")["state"])


class Refuses(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class Bucket:
    """The few calls of S3 that radar/files.py makes."""

    def __init__(self):
        self.has, self.puts, self.gets, self.broken = {}, 0, [], False

    def tag(self, key):
        return f'"{hashlib.md5(self.has[key]).hexdigest()}"' if key in self.has else None

    def get_paginator(self, _):
        return self

    def paginate(self, Bucket, Prefix):
        if self.broken:
            raise OSError("no bucket")
        when = datetime(2026, 12, 1, tzinfo=timezone.utc)
        return [{"Contents": [{"Key": k, "ETag": self.tag(k), "LastModified": when}]} for k in list(self.has) if k.startswith(Prefix)] or [{}]

    def put_object(self, Bucket, Key, Body, IfMatch=None, IfNoneMatch=None):
        if IfMatch and IfMatch.strip('"') != (self.tag(Key) or "").strip('"') or IfNoneMatch and Key in self.has:
            raise Refuses("PreconditionFailed")
        self.puts += 1
        self.has[Key] = Body if isinstance(Body, bytes) else Body.read()
        return {"ETag": self.tag(Key)}

    def get_object(self, Bucket, Key):
        self.gets.append(Key)
        if Key not in self.has:
            raise Refuses("NoSuchKey")
        return {"Body": io.BytesIO(self.has[Key]), "ETag": self.tag(Key)}

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            del self.has[o["Key"]]
        return {}


class Files(Base):
    def setUp(self):
        super().setUp()
        self.s3 = Bucket()
        files.BASE.clear()
        for p in (mock.patch.dict("os.environ", {"RADAR_BUCKET": "test"}), mock.patch.object(files, "s3", lambda: self.s3)):
            p.start()
            self.addCleanup(p.stop)

    def folder(self, slug):
        return {p.relative_to(app.PEOPLE / slug).as_posix(): p.read_bytes() for p in (app.PEOPLE / slug).rglob("*") if p.is_file()}

    def test_a_server_without_the_folder_gets_it_back(self):
        ann, bob = self.person("ann", "ann-1"), self.person("bob", "bob-1")
        (app.PEOPLE / "ann-1" / "cv.pdf").write_bytes(b"%PDF-ann")
        files.save(app.PEOPLE, "ann-1")
        before, puts = self.folder("ann-1"), self.s3.puts
        files.save(app.PEOPLE, "ann-1")
        self.assertEqual(self.s3.puts, puts)  # nothing changed, nothing sent
        shutil.rmtree(app.PEOPLE / "ann-1")
        self.assertEqual(self.ask("/p/ann-1/jobs.json", cookie=bob).status, 404)
        self.assertFalse((app.PEOPLE / "ann-1").exists())  # somebody else's request doesn't even bring it here
        self.assertEqual(self.ask("/p/ann-1/jobs.json", cookie=ann).status, 200)
        self.assertEqual(self.folder("ann-1"), before)
        next(p for p in (app.PEOPLE / "ann-1").rglob("*.json")).unlink()
        files.save(app.PEOPLE, "ann-1")
        self.assertEqual(len(self.s3.has), len(before) - 1)

    def test_half_a_folder_never_replaces_the_whole_one(self):
        ann = self.person("ann", "ann-1")
        (app.PEOPLE / "ann-1" / "cv.pdf").write_bytes(b"%PDF-ann")
        files.save(app.PEOPLE, "ann-1")
        had = dict(self.s3.has)
        shutil.rmtree(app.PEOPLE / "ann-1")
        with mock.patch.object(self.s3, "get_object", side_effect=OSError), mock.patch("traceback.print_exc"):
            self.assertEqual(self.ask("/p/ann-1/jobs.json", cookie=ann).status, 503)
        self.assertEqual(list(app.PEOPLE.iterdir()), [])
        files.save(app.PEOPLE, "ann-1")
        self.assertEqual(self.s3.has, had)

    def test_closing_an_account_empties_the_bucket_or_says_it_did_not(self):
        ann = self.person("ann", "ann-1")
        (app.PEOPLE / "ann-1" / "cv.pdf").write_bytes(b"%PDF-ann")
        files.save(app.PEOPLE, "ann-1")
        self.s3.broken = True
        with mock.patch("traceback.print_exc"):
            self.assertEqual(self.ask("/api/close", {"password": PW}, cookie=ann).status, 500)
        self.assertTrue((app.PEOPLE / "ann-1").exists())
        self.assertEqual(self.ask("/api/people", cookie=ann).status, 200)
        self.s3.broken = False
        self.assertEqual(self.ask("/api/close", {"password": PW}, cookie=ann).status, 200)
        self.assertEqual(self.s3.has, {})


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
        self.assertEqual(self.ask("/api/signin", b"{}").status, 404)


if __name__ == "__main__":
    unittest.main()
