"""On AWS several copies of the app serve the same people: nothing gets lost between them, searches run apart, and only whoever runs
the app sees the admin page. Nothing goes online: Amplify, S3 and Lambda are stand-ins. Run: python tests/test_cloud.py"""

import base64
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
import test_accounts as base  # noqa: E402

from radar import accounts, admin, app, cloud, files  # noqa: E402

JOB = {"title": "Analyst", "company": "Co", "text": "We are looking for an analyst. " * 20}


class Copies(base.Base):
    """`self.here(n)` makes this process act as copy number n of the app: its own disk, the same bucket and database."""

    env = {"RADAR_ACCOUNTS": "1", "RADAR_BUCKET": "test", "RADAR_WORKER": "work", "RADAR_ADMIN": "boss@example.com"}

    def setUp(self):
        super().setUp()
        self.s3, self.asked, self.disks = base.Bucket(), [], {}
        self.patch(mock.patch.object(files, "s3", lambda: self.s3))
        self.patch(mock.patch("boto3.client", lambda _: self))
        files.BASE.clear()

    def patch(self, p):
        p.start()
        self.addCleanup(p.stop)

    def invoke(self, FunctionName, InvocationType, Payload):
        self.asked.append(json.loads(Payload))

    def here(self, n):
        if n not in self.disks:
            t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            self.addCleanup(t.cleanup)
            self.disks[n] = (Path(t.name), {})
        app.PEOPLE, files.BASE = self.disks[n]

    def person(self, name, slug):
        cookie = super().person(name, slug)
        files.save(self.people, slug)
        self.here(1)
        return cookie

    def work(self, code=0, says=()):
        """The other function does the next thing it was asked, on a disk of its own."""
        self.here("work")
        t = threading.Thread(target=app.work, args=(self.asked.pop(0),))
        n = len(base.started)
        real = base.Proc.__init__

        def init(p, *a, **k):
            real(p, *a, **k)
            p.stdout = iter([s + "\n" for s in says])

        with mock.patch.object(base.Proc, "__init__", init):
            t.start()
            end = time.time() + 5
            while len(base.started) == n and time.time() < end and t.is_alive():
                time.sleep(0.01)
            if len(base.started) > n:
                base.started[-1].end(code)
            t.join(10)
        self.here(1)

    def state(self, slug, cookie):
        return json.loads(self.ask(f"/api/state/{slug}", cookie=cookie).text)


class Shared(Copies):
    def test_a_change_in_one_copy_is_seen_by_the_others(self):
        ann = self.person("ann", "ann-1")
        self.assertEqual(self.ask("/api/tracker/ann-1", {"A": {"status": "applied", "updated": "2026-01-01"}}, ann).status, 200)
        self.here(2)
        self.assertIn('"A"', self.ask("/api/tracker/ann-1", cookie=ann).text)
        self.ask("/api/tracker/ann-1", {"B": {"saved": True, "updated": "2026-01-01"}}, ann)
        self.here(1)
        self.assertEqual(set(json.loads(self.ask("/api/tracker/ann-1", cookie=ann).text)["tracker"]), {"SECRET", "A", "B"})

    def test_two_copies_changing_the_same_file_lose_nothing(self):
        ann = self.person("ann", "ann-1")
        real, once = app.merge_tracker, []

        def meanwhile(d, recs):
            if not once:  # just before this copy saves, another one does
                once.append(1)
                self.s3.has["people/ann-1/data/tracker.json"] = b'{"OTHER":{"status":"applied"}}'
            return real(d, recs)

        with mock.patch.object(app, "merge_tracker", meanwhile):
            r = self.ask("/api/tracker/ann-1", {"MINE": {"saved": True, "updated": "2026-01-01"}}, ann)
        self.assertEqual(r.status, 200)
        self.assertEqual(set(json.loads(self.s3.has["people/ann-1/data/tracker.json"])), {"OTHER", "MINE"})
        self.assertEqual(set(json.loads(r.text)["tracker"]), {"OTHER", "MINE"})

    def test_a_change_that_cant_be_saved_is_never_called_saved(self):
        ann = self.person("ann", "ann-1")
        with mock.patch.object(self.s3, "put_object", side_effect=OSError), mock.patch("traceback.print_exc"):
            r = self.ask("/api/tracker/ann-1", {"A": {"saved": True, "updated": "2026-01-01"}}, ann)
        self.assertEqual(r.status, 503)
        self.assertIn("couldn't be saved", r.text)

    def test_big_files_come_only_when_asked_for(self):
        ann = self.person("ann", "ann-1")
        self.s3.has["people/ann-1/site/cv/one.pdf"] = b"%PDF one"
        self.s3.has["people/ann-1/output/cv/One.pdf"] = b"%PDF one"
        self.assertEqual(self.ask("/p/ann-1/jobs.json", cookie=ann).status, 200)
        self.assertFalse([k for k in self.s3.gets if k.endswith("ne.pdf")])
        self.assertEqual(self.ask("/p/ann-1/cv/one.pdf?v=1", cookie=ann).text, "%PDF one")
        self.ask("/api/tracker/ann-1", {"A": {"saved": True, "updated": "2026-01-01"}}, ann)
        self.assertIn("people/ann-1/output/cv/One.pdf", self.s3.has)  # not having it here doesn't delete it there

    def test_what_is_learnt_about_employers_adds_up(self):
        self.here(1)
        d = self.disks[1][0]
        for mine in ({"A": 1}, {"B": 2}):
            (d / "companies.json").write_text(json.dumps(mine))
            files.save_shared(d)
        self.assertEqual(json.loads(self.s3.has["shared/companies.json"]), {"A": 1, "B": 2})

    def test_a_small_disk_keeps_only_the_last_people(self):
        self.here(1)
        for i in range(8):
            (app.PEOPLE / f"p{i}").mkdir()
            files.BASE[f"p{i}"] = {}
        files.tidy(app.PEOPLE)
        self.assertEqual(sorted(p.name for p in app.PEOPLE.iterdir()), [f"p{i}" for i in range(2, 8)])


class Apart(Copies):
    def test_a_search_from_start_to_end(self):
        ann = self.person("ann", "ann-1")
        self.assertEqual(self.ask("/api/retry/ann-1", b"{}", ann).status, 200)
        self.assertEqual(base.started, [])  # nothing runs on the copy that answers the pages
        self.assertEqual(self.asked[0]["args"], ["run", "ann-1"])
        self.here(2)
        self.assertEqual(self.state("ann-1", ann)["progress"]["running"], True)
        self.assertEqual(self.ask("/api/retry/ann-1", b"{}", ann).status, 200)
        self.assertEqual(len(self.asked), 1)  # one at a time
        self.ask("/api/tracker/ann-1", {"NEW": {"saved": True, "updated": "2026-01-01"}}, ann)  # life goes on meanwhile
        self.work(says=["> build.py --candidates", "their CV says something private"])
        s = self.state("ann-1", ann)
        self.assertEqual((s["state"]["stage"], s["progress"]["running"], len(s["progress"]["done"])), ("done", False, 2))
        self.assertIn("NEW", self.ask("/api/tracker/ann-1", cookie=ann).text)
        self.assertNotIn("private", json.dumps(accounts.jobs("ann-1")))  # only the steps go to the database
        self.assertEqual(accounts.left(self.uid("ann"))["run"]["left"], 2)

    def test_a_failed_search_is_given_back(self):
        ann = self.person("ann", "ann-1")
        self.ask("/api/retry/ann-1", b"{}", ann)
        self.work(code=1, says=["No open jobs match yet. Add more roles or cities."])
        self.assertEqual(self.state("ann-1", ann)["state"]["error"], "No open jobs match yet. Add more roles or cities.")
        self.assertEqual(accounts.left(self.uid("ann"))["run"]["left"], 3)

    def test_an_odd_error_doesnt_show_their_cv_to_the_admin(self):
        ann = self.person("ann", "ann-1")
        self.ask("/api/retry/ann-1", b"{}", ann)
        self.work(code=1, says=["ValueError: can't read 'Ann Smith, 12 High Street'"])
        self.assertRegex(accounts.jobs("ann-1")[0]["error"], r"^ValueError \(")

    def test_a_search_that_dies_doesnt_leave_them_waiting(self):
        ann = self.person("ann", "ann-1")
        self.ask("/api/retry/ann-1", b"{}", ann)
        self.asked.clear()
        self.server("PATCH", "/rest/usage?id=gt.0", {"beat": accounts.stamp(-300)})
        s = self.state("ann-1", ann)
        self.assertEqual((s["state"]["stage"], s["state"]["failed"]), ("error", "run"))
        self.assertEqual(self.ask("/api/retry/ann-1", b"{}", ann).status, 200)
        self.assertEqual(accounts.left(self.uid("ann"))["run"]["left"], 2)  # only the one that is running now counts

    def test_the_same_request_twice_runs_once(self):
        ann = self.person("ann", "ann-1")
        self.ask("/api/retry/ann-1", b"{}", ann)
        self.asked *= 2
        self.work()
        self.work()
        self.assertEqual(len(base.started), 1)

    def test_a_new_person_answers_while_their_cv_is_read(self):
        ann = self.join("ann")
        self.here(1)
        slug = json.loads(self.ask("/api/upload?name=Ann", base.PDF, ann, "application/pdf").text)["slug"]
        self.here(2)
        with mock.patch("radar.steps.apply_answers"):
            self.assertEqual(self.ask(f"/api/answers/{slug}", {"roles": ["Analyst"]}, ann).status, 200)
            self.assertEqual(len(self.asked), 1)  # the search waits for the CV
            self.work()
        self.assertEqual([j["kind"] for j in self.asked], ["run"])  # and starts by itself
        self.assertEqual(self.state(slug, ann)["state"]["stage"], "running")

    def test_a_cv_read_at_the_second_try_shows_the_searchs_steps(self):
        ann = self.join("ann")
        slug = json.loads(self.ask("/api/upload?name=Ann", base.PDF, ann, "application/pdf").text)["slug"]
        self.work(code=1, says=["Claude API error 400 during read CV"])
        st = self.state(slug, ann)["state"]
        self.assertEqual((st["stage"], st["failed"], st["ours"]), ("error", "init", True))
        self.ask(f"/api/retry/{slug}", b"{}", ann)
        with mock.patch("radar.steps.apply_answers"):
            self.ask(f"/api/answers/{slug}", {"roles": ["Analyst"]}, ann)
            self.work()
        s = self.state(slug, ann)
        self.assertEqual((s["state"]["stage"], s["state"]["failed"]), ("running", None))  # else the page shows only "Reading your CV"
        self.assertGreater(len(s["progress"]["steps"]), 5)

    def test_an_added_job_is_waited_for(self):
        ann = self.person("ann", "ann-1")
        r = self.ask("/api/own/ann-1", JOB, ann)
        self.assertEqual(r.status, 202)
        wait = f"/api/wait/ann-1?id={json.loads(r.text)['wait']}"
        self.assertEqual(self.ask(wait, cookie=ann).status, 202)
        self.assertEqual(self.ask("/api/own/ann-1", JOB, ann).status, 400)  # one at a time
        with mock.patch.object(app, "step", side_effect=ValueError("This ad is in no language we read.")):
            self.work()
        self.assertEqual(json.loads(self.ask(wait, cookie=ann).text), {"error": "This ad is in no language we read."})
        wait = f"/api/wait/ann-1?id={json.loads(self.ask('/api/own/ann-1', JOB, ann).text)['wait']}"

        def step(*_):
            p = app.pdir("ann-1") / "site" / "jobs.json"
            p.write_text(json.dumps({"jobs": [], "own": [{"id": "own-1"}]}))

        with mock.patch.object(app, "step", step):
            self.work()
        self.assertEqual(json.loads(self.ask(wait, cookie=ann).text)["own"], [{"id": "own-1"}])
        bob = self.person("bob", "bob-1")
        self.assertEqual(self.ask(wait, cookie=bob).status, 404)
        self.assertEqual(self.ask(wait.replace("ann-1", "bob-1"), cookie=bob).status, 404)

    def test_what_cant_be_handed_over_is_given_back(self):
        ann = self.person("ann", "ann-1")
        with mock.patch.object(self, "invoke", side_effect=OSError), mock.patch("traceback.print_exc"):
            self.assertEqual(self.ask("/api/retry/ann-1", b"{}", ann).status, 500)
        self.assertEqual(accounts.left(self.uid("ann"))["run"]["left"], 3)
        self.assertEqual(self.ask("/api/retry/ann-1", b"{}", ann).status, 200)


class Admin(Copies):
    def test_only_the_person_who_runs_it(self):
        ann, boss = self.person("ann", "ann-1"), self.join("boss")
        for cookie, page, api in (("", 302, 401), (ann, 404, 404), (boss, 200, 200)):
            self.assertEqual((self.ask("/admin", cookie=cookie).status, self.ask("/api/admin", cookie=cookie).status), (page, api))
        self.assertEqual(self.ask("/api/admin", {"do": "pause", "on": True}, ann).status, 404)
        self.assertEqual(self.ask("/admin.html", cookie=boss).status, 404)
        self.assertEqual(self.ask("/api/retry/ann-1", b"{}", boss).status, 404)  # being in charge opens nobody's folder
        with mock.patch.dict("os.environ", {"RADAR_ADMIN": ""}):
            self.assertEqual(self.ask("/api/admin", cookie=boss).status, 404)

    def test_what_it_shows(self):
        ann, boss = self.person("ann", "ann-1"), self.join("boss")
        self.ask("/api/retry/ann-1", b"{}", ann)
        real = app._follow

        def follow(slug, j):
            app.costs.add(app.pdir(slug) / "data", "pick 15", 0.25, credits=90)
            return real(slug, j)

        with mock.patch.object(app, "_follow", follow):
            self.work()
        self.ask("/api/seen/ann-1", {"kind": "open"}, ann)
        self.ask("/api/seen/ann-1", {"kind": "anything"}, ann)
        for _ in range(2):  # the page sends everything it has more than once
            self.ask("/api/tracker/ann-1", {"SECRET-9": {"saved": True, "status": "applied", "updated": "2026-01-01"}}, ann)
        r = self.ask("/api/admin", cookie=boss)
        d = json.loads(r.text)
        self.assertNotIn("SECRET", r.text)
        self.assertEqual({k: d["month"][k] for k in ("usd", "credits", "searches", "failed")}, {"usd": 0.25, "credits": 90, "searches": 1, "failed": 0})
        p = next(p for p in d["people"] if p["name"] == "ann")
        self.assertEqual((p["used"], p["most"], p["searches"], p["did"]), (1, 3, 1, {"open": 1, "saved": 1, "applied": 1}))
        self.assertEqual((d["runs"][0]["who"], d["runs"][0]["state"], d["runs"][0]["usd"]), ("ann", "done", 0.25))
        self.assertEqual(self.ask("/api/close", {"password": base.PW}, ann).status, 200)
        d = json.loads(self.ask("/api/admin", cookie=boss).text)
        self.assertEqual((d["month"]["usd"], d["runs"][0]["who"], len(d["people"])), (0.25, "Closed account", 1))  # the money was still spent
        self.assertEqual([r["slug"] for r in self.server("GET", "/rest/usage?id=gt.0&order=id")], [None])

    def test_the_brakes(self):
        ann, boss = self.person("ann", "ann-1"), self.join("boss")
        act = lambda **a: self.ask("/api/admin", a, boss)  # noqa: E731
        self.assertEqual(act(do="pause", on=True).status, 200)
        self.assertIn("paused for now", self.ask("/api/retry/ann-1", b"{}", ann).text)
        self.assertEqual(self.ask("/p/ann-1/jobs.json", cookie=ann).status, 200)
        act(do="pause", on=False)
        self.assertEqual(act(do="limit", id=self.uid("ann"), most=0).status, 200)
        self.assertIn("used your 0 searches", self.ask("/api/retry/ann-1", b"{}", ann).text)
        act(do="limit", id=self.uid("ann"), most=7)
        self.assertEqual(accounts.left(self.uid("ann"))["run"]["of"], 7)
        self.assertEqual([act(do="limit", id=self.uid("ann"), most=m).status for m in (-1, 101, True, "5", None)], [400] * 5)
        self.assertEqual((act(do="limit", id="nobody", most=1).status, act(do="drop").status), (400, 400))

    def test_invitations(self):
        boss = self.join("boss")
        links = [json.loads(self.ask("/api/admin", {"do": "invite", "note": n}, boss).text)["link"].split("code=")[1] for n in ("Marta", "Leo")]
        got = {i["note"]: i for i in admin.overview()["invites"] if i["note"]}
        self.assertEqual((set(got), got["Marta"]["used"]), ({"Marta", "Leo"}, False))
        self.assertNotIn(links[0], json.dumps(got))
        self.ask("/api/admin", {"do": "uninvite", "id": got["Leo"]["id"]}, boss)
        new = {"name": "x", "password": base.PW}
        self.assertEqual([self.ask("/api/signup", {**new, "email": f"{c[:4].lower().strip('-_')}x@example.com", "code": c}).status for c in links], [200, 400])


class Door(Copies):
    """radar/cloud.py: a request as AWS sends it, and its answer as AWS wants it."""

    def setUp(self):
        super().setUp()
        self.patch(mock.patch.dict("os.environ", {"RADAR_DOOR": "the door", "RADAR_URL": "http://localhost:8770"}))
        self.patch(mock.patch.object(cloud, "READY", {"app": app, "port": self.srv.server_port}))

    def come(self, path, body=None, door="the door", **headers):
        path, _, query = path.partition("?")
        event = {
            "requestContext": {"http": {"method": "GET" if body is None else "POST"}},
            "rawPath": path,
            "rawQueryString": query,
            "headers": {"x-radar-door": door, "x-radar-address": "9.9.9.9", "content-type": "application/json", **headers},
            "cookies": [f"radar_session={self.cookie}"] if self.cookie else [],
        }
        if body is not None:
            event |= {"body": base64.b64encode(json.dumps(body).encode()).decode(), "isBase64Encoded": True}
        r = cloud.web(event)
        r["text"] = base64.b64decode(r["body"]).decode() if r.get("isBase64Encoded") else r["body"]
        return r

    def test_requests_come_in_only_by_the_door(self):
        self.cookie = self.person("ann", "ann-1")
        self.assertEqual(self.come("/p/ann-1/jobs.json")["statusCode"], 200)
        for door in ("", "the doo", "ñ"):
            self.assertEqual(self.come("/p/ann-1/jobs.json", door=door)["statusCode"], 403)
        with mock.patch.dict("os.environ", {"RADAR_DOOR": ""}):
            self.assertEqual(self.come("/p/ann-1/jobs.json", door="")["statusCode"], 403)
        self.assertEqual(self.come("/api/tracker/ann-1", {}, origin="http://localhost:8770")["statusCode"], 200)
        self.assertEqual(self.come("/api/tracker/ann-1", {}, origin="https://evil.example")["statusCode"], 403)

    def test_signing_in(self):
        self.cookie = ""
        self.join("ann")
        with mock.patch.object(accounts, "sign_in", wraps=accounts.sign_in) as asked:
            r = self.come("/api/signin", {"email": "ann@example.com", "password": base.PW})
        self.assertEqual((r["statusCode"], len(r["cookies"]), asked.call_args.args[2]), (200, 1, "9.9.9.9"))
        self.cookie = r["cookies"][0].split(";")[0].split("=", 1)[1]
        self.assertIn("ann@example.com", self.come("/api/account")["text"])


if __name__ == "__main__":
    unittest.main()
