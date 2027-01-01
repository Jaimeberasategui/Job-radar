"""People to reach out to, undoing CV changes, and updating a CV. No network, no Claude, no spend: python tests/test_people_and_cv_edits.py"""

import contextlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
argv, sys.argv = sys.argv, [sys.argv[0], "--person", "example"]  # cv_render reads whose folder to use on import
import cv_render  # noqa: E402
import cvdoc  # noqa: E402

sys.argv = argv
from radar import app, people  # noqa: E402

PERSONAL = {"RADAR_CONTACTS": "1", "RADAR_LINKEDIN": "1"}  # both are off unless someone turns them on for themselves

TODAY = date(2026, 12, 1)
PICK = {"id": "j1", "company": "Acme", "title": "Analyst", "domain": "acme.com", "titles": ["Analyst"], "country": "Spain", "peers": ["peer.com"]}


def row(name, site, start, past=(), url="https://www.linkedin.com/in/x"):
    return {
        "crustdata_person_id": name,
        "basic_profile": {"name": name, "location": {"country": "Spain"}},
        "social_handles": {"professional_network_identifier": {"profile_url": url}},
        "experience": {
            "employment_details": {
                "current": [{"name": site.split(".")[0], "title": "Analyst", "company_website": site, "start_date": start}],
                "past": list(past),
            }
        },
    }


def mate(name, title, place="Madrid, Spain", site="acme.com", url=None):
    first, last = name.split()
    return {
        "emp_id": name,
        "first_name": first,
        "last_name": last,
        "title": title,
        "employee_linkedin": url or f"https://www.linkedin.com/in/{first}",
        "company_url": site,
        "locality": place,
    }


def dump(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


class WhoIsFound(unittest.TestCase):
    def look(self, answer, usd=1.0, pick=PICK, broke=False):
        self.asked = []

        def call(endpoint, body):
            if endpoint == people.FREE_SEARCH:
                kind = "hiring" if "Recruiter" in json.dumps(body) else "colleague" if "acme.com" in json.dumps(body) else "near"
                self.asked.append(kind)
                return {"data": answer.get(kind, [])}, 0, {}
            if broke:
                self.asked.append("refused")
                raise people.NoCredit("top up")
            kind = "joined" if "acme.com" in json.dumps(body) else "similar" if "peer.com" in json.dumps(body) else "role"
            self.asked.append(kind)
            rows = answer.get(kind, [])
            return {"profiles": rows}, 0.009 * len(rows), {}

        return people.find_for(pick, TODAY, call, people.Budget(usd))

    def test_recent_joiners_come_first(self):
        kind, found = self.look({"joined": [row("Ana", "acme.com", "2026-10-01")], "similar": [row("Bo", "peer.com", "2026-10-01")]})
        self.assertEqual((kind, [p["name"] for p in found], self.asked), ("joined", ["Ana"], ["joined"]))

    def test_similar_companies_then_same_role(self):
        self.assertEqual(self.look({"similar": [row("Bo", "peer.com", "2026-03-01")]})[0], "similar")
        self.assertEqual(self.look({"role": [row("Cy", "else.com", "2026-03-01")]})[0], "role")
        self.assertEqual(self.look({}), ("none", []))

    def test_a_promotion_or_an_old_start_is_not_a_joiner(self):
        moved = row("Ana", "acme.com", "2026-10-01", [{"name": "acme", "title": "Intern", "company_website": "acme.com", "start_date": "2024-01-01"}])
        self.assertEqual(self.look({"joined": [moved, row("Old", "acme.com", "2020-01-01"), row("NoLink", "acme.com", "2026-10-01", url="")]})[0], "none")

    def test_someone_at_the_company_is_never_called_similar(self):
        self.assertEqual(self.look({"role": [row("Ana", "acme.com", "2026-02-01")]})[0], "none")

    def test_the_spending_limit_stops_the_search_before_it_is_passed(self):
        self.assertEqual(self.look({}, usd=0.01), (None, []))
        self.assertEqual(self.asked, ["colleague", "hiring", "near"])  # only the free ones

    def test_an_empty_balance_still_finds_people_who_work_there(self):
        kind, found = self.look({"colleague": [mate("Ana Diaz", "analyst")]}, broke=True)
        self.assertEqual((kind, found[0]["title"], found[0]["since"]), ("colleague", "Analyst", ""))
        self.assertEqual(self.asked, ["refused", "colleague"])  # refused once, then not asked again
        self.assertEqual(self.look({}, broke=True)[0], None)  # nobody at all: not saved as "none", so it can be tried again

    def test_recruiters_when_nobody_does_that_job_there(self):
        self.assertEqual(self.look({"hiring": [mate("Bo Lee", "Recruiter")]})[0], "hiring")

    def test_same_role_at_a_similar_company_for_free(self):
        kind, found = self.look({"near": [mate("Cy Mo", "Analyst", site="peer.com"), mate("At Ac", "Analyst")]}, broke=True)
        self.assertEqual((kind, [p["name"] for p in found]), ("similar", ["Cy Mo"]))

    def test_a_recruiter_is_not_called_a_colleague(self):
        self.assertEqual(self.look({"colleague": [mate("Re Cr", "Analyst Recruitment")]})[0], "none")

    def test_colleagues_near_the_role_and_country_come_first(self):
        _, found = self.look(
            {
                "colleague": [
                    mate("Vi Pe", "VP Analytics"),
                    mate("Al Fr", "Analyst", "Paris, France"),
                    mate("Es Pa", "Analyst"),
                    mate("Ex On", "Former Analyst"),
                    mate("No Co", "Analyst", site="other.com"),
                    mate("No Li", "Analyst", url="https://evil.com/in/x"),
                ]
            }
        )
        self.assertEqual([p["name"] for p in found], ["Es Pa", "Al Fr"])

    def test_job_titles_without_claude(self):
        for title, want in (
            ("Junior Product Manager", "Product Manager"),
            ("Operations Analyst – Global Merchandising", "Operations Analyst"),
            ("Graduate Programme 2027: Strategy", "Programme 2027"),
        ):
            self.assertEqual(people.plain_titles(title), [want])


class Email(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        dump(self.d / "data/people.json", {"j1": {"people": [{"id": "a", "name": "Ana", "domain": "acme.com", "linkedin": "https://l"}]}})

    def find(self, res, **k):
        self.calls = []

        def call(*a):
            self.calls.append(a)
            return res, 0, {}

        return people.find_email(self.d, "j1", "a", call=call, **k)

    def test_verified_only_when_the_source_says_so(self):
        self.assertTrue(self.find({"output": {"email": "ana@acme.com", "verified": True}})["email_valid"])

    def test_false_and_missing_are_not_verified(self):
        self.assertFalse(self.find({"output": {"email": "ana@acme.com", "verified": False}})["email_valid"])

    def test_paid_sources_wait_for_a_yes(self):
        miss = {
            "output": {"email": None},
            "_treg": {"stopped_before": {"estimated_cost_usd": 0.0195}, "paid_retry": {"headers": {"X-Treg-Route-Exclude": "a,b"}}},
        }
        self.assertEqual(self.find(miss)["email_paid"], 0.0195)
        self.assertTrue(self.calls[0][0].endswith(":free"))
        self.find(miss)
        self.assertEqual(self.calls, [])  # asking again without the yes costs nothing
        p = self.find({"output": {"email": "ana@acme.com", "verified": True}}, paid=True)
        self.assertEqual((self.calls[0][0], self.calls[0][3], p["email"]), (people.EMAIL, "a,b", "ana@acme.com"))
        self.assertNotIn("email_paid", p)


class UndoChanges(unittest.TestCase):
    """cv_render.make on a real (fictional) CV: undo one, undo all, put back."""

    def setUp(self):
        self.src = ROOT / "tests/cvs/uk_graduate.pdf"
        self.U = cvdoc.units(self.src)
        d = Path(tempfile.mkdtemp())
        for name in ("CVDIR", "PDFDIR"):
            (d / name).mkdir()
            p = mock.patch.object(cv_render, name, d / name)
            p.start()
            self.addCleanup(p.stop)
        self.d = d
        lid, lst = next((k, v) for k, v in self.U["lists"].items() if len(v["items"]) > 1)
        ids = [i["id"] for i in lst["items"]]
        long = next(i for i in self.U["items"] if len(i["text"].split()) > 8 and i["id"] not in ids)
        words = long["text"].split()
        self.edit, self.list = long["id"], lid
        self.t = {
            "id": "j",
            "bucket": "spain",
            "rank": 1,
            "company": "Acme",
            "title": "Analyst",
            "tailor": True,
            "tailoring": {
                "pdf_edits": {long["id"]: " ".join(words[:-2] + [words[-1]])},
                "pdf_orders": {lid: ids[::-1]},
                "pdf_before": {long["id"]: long["text"]},
                "pdf_why": {long["id"]: "Shorter."},
            },
        }

    def make(self, off):
        self.t["off"] = off
        cv_render.make(self.t, self.U, self.src, "Zed", {})
        ch = self.t["changes"]
        return {c["id"]: c["on"] for c in ch["reworded"] + ch["reordered"]}

    def test_undo_one_all_and_put_back(self):
        both = self.make([])
        self.assertEqual(both, {self.edit: True, self.list: True})
        self.assertTrue((self.d / "CVDIR" / "spain-1-Acme-marked.pdf").exists())
        self.assertEqual(self.make([self.edit]), {self.edit: False, self.list: True})
        self.assertEqual(self.make([self.edit, self.list]), {self.edit: False, self.list: False})
        self.assertEqual((self.t["cv"], self.t["marked"]), ("cv/base.pdf", None))
        self.assertFalse((self.d / "CVDIR" / "spain-1-Acme.pdf").exists())
        self.assertEqual(self.make([]), both)
        self.assertEqual(self.t["changes"]["reworded"][0]["why"], "Shorter.")

    def test_the_download_has_no_highlights(self):
        self.make([])
        import fitz

        fills = lambda f: sum(1 for p in fitz.open(f) for d in p.get_drawings() if d.get("fill") and abs(d["fill"][2] - 0.2) < 0.02 and d["fill"][0] > 0.98)  # noqa: E731
        self.assertEqual(fills(self.d / "CVDIR" / "spain-1-Acme.pdf"), 0)
        self.assertGreater(fills(self.d / "CVDIR" / "spain-1-Acme-marked.pdf"), 0)


class Api(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        z = self.z = self.d / "zed"
        dump(z / "data/top15.json", [{"id": "j1", "company": "Acme", "tailor": True, "tailoring": {"pdf_edits": {"u1": "x"}, "pdf_orders": {}}}])
        dump(z / "site/jobs.json", {"jobs": [], "top15": []})
        dump(z / "data/profile.json", {"name": "Zed"})
        dump(z / "data/cv_base.json", {"name": "old"})
        (z / "cv.pdf").write_bytes(b"%PDF old")
        self.start = mock.Mock()
        for p in (
            mock.patch.object(app, "PEOPLE", self.d),
            mock.patch.object(app, "start", self.start),
            mock.patch.dict(app.JOBS, clear=True),
            mock.patch.dict("os.environ", PERSONAL),
        ):
            p.start()
            self.addCleanup(p.stop)
        srv = app.http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}/api/"

    def post(self, path, body, ctype="application/json"):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + path, data=body, headers={"Content-Type": ctype})) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def busy(self):
        app.JOBS["zed"] = {"proc": mock.Mock(poll=lambda: None), "lines": [], "kind": "run", "started": 0}

    def test_other_sites_and_bad_ids_are_refused(self):
        for path in ("cv/zed", "people/zed", "email/zed"):
            self.assertEqual(self.post(path, {"id": "j1"}, "text/plain")[0], 400, path)
        self.assertEqual(self.post("renew/zed", b"%PDF new", "text/plain")[0], 400)
        self.assertEqual(self.post("renew/zed", b"hello", "application/pdf")[0], 400)
        self.assertEqual(self.post("cv/zed", {"id": "j1", "off": ["nope"]})[0], 400)
        self.assertEqual(self.post("cv/nobody", {"id": "j1"})[0], 404)
        self.start.assert_not_called()

    def test_one_request_looks_up_every_pick(self):
        def find(d, ids):
            self.assertEqual(ids, ["j1"])
            dump(d / "data/people.json", {"j1": {"kind": "colleague", "people": [{"id": "a"}]}})

        with mock.patch.object(people, "find", side_effect=find):
            code, got = self.post("people/zed", {"id": "all"})
        self.assertEqual((code, list(got["people"])), (200, ["j1"]))
        self.assertIn("j1", json.loads((self.z / "site/jobs.json").read_text(encoding="utf-8"))["people"])

    def test_people_cannot_be_looked_up_when_that_is_off(self):
        with mock.patch.dict("os.environ", {"RADAR_CONTACTS": ""}), mock.patch.object(people, "find") as find:
            self.assertEqual(self.post("people/zed", {"id": "all"})[0], 403)
            self.assertEqual(self.post("email/zed", {"id": "j1", "person": "a", "paid": True})[0], 403)
        find.assert_not_called()

    def test_a_missing_folder_is_not_answered_like_an_old_app(self):
        self.assertNotEqual(self.post("people/nobody", {"id": "j1"})[1]["error"], "not found")  # the page reads that as "restart the app"

    def test_steps_that_run_together_are_both_shown_as_running(self):
        def at(*lines):
            app.JOBS["zed"] = {"proc": mock.Mock(poll=lambda: None), "lines": lines, "kind": "run", "started": 0}
            p = app.progress("zed", app.current("zed"))
            return p["now"], len(p["done"])

        self.assertEqual(at("> fetch_jobs.py")[0], ["Searching LinkedIn for roles"])
        cvs, ppl = "Printing your tailored CVs", app.PEOPLE_STEP
        self.assertEqual(at("> pick the 15", "> cv_render.py", "> people who joined recently"), ([cvs, ppl], 1))
        self.assertEqual(at("> pick the 15", "> cv_render.py", "> people who joined recently", "[done] cv_render.py"), ([ppl], 2))
        self.assertEqual(at("> cv_render.py", "> people who joined recently", "> enrich_site.py")[0], ["Placing companies on the map"])

    def test_nothing_changes_while_a_search_runs(self):
        self.busy()
        self.assertEqual(self.post("cv/zed", {"id": "j1", "off": []})[0], 409)
        self.assertEqual(self.post("renew/zed", b"%PDF new", "application/pdf")[0], 409)
        self.assertEqual((self.z / "cv.pdf").read_bytes(), b"%PDF old")

    def test_a_failed_print_leaves_the_saved_choice_as_it_was(self):
        before = (self.z / "data/top15.json").read_bytes()
        with mock.patch.object(app, "print_cvs", return_value=False):
            self.assertEqual(self.post("cv/zed", {"id": "j1", "off": ["u1"]})[0], 400)
        self.assertEqual((self.z / "data/top15.json").read_bytes(), before)

    def test_an_unexpected_error_still_gets_an_answer(self):
        with mock.patch.object(app, "print_cvs", side_effect=RuntimeError("boom")), mock.patch("traceback.print_exc"):
            code, got = self.post("cv/zed", {"id": "j1", "off": ["u1"]})
        self.assertEqual(code, 500)
        self.assertIn("error", got)

    def finish(self, code):
        proc = mock.Mock(poll=lambda: code, returncode=code, stdout=[], wait=lambda: code)
        app.JOBS["zed"] = {"proc": proc, "lines": ["ValueError: bad"], "kind": "init", "started": 0, "use": None, "before": 0}
        app._pump("zed")
        return json.loads((self.z / "data/app_state.json").read_text(encoding="utf-8"))

    def test_a_cv_that_cannot_be_read_puts_the_old_one_back(self):
        self.assertEqual(self.post("renew/zed?then=same", b"%PDF new", "application/pdf")[0], 200)
        self.assertEqual((self.z / "cv.pdf").read_bytes(), b"%PDF new")
        dump(self.z / "data/cv_base.json", {"name": "half"})
        st = self.finish(1)
        self.assertEqual((self.z / "cv.pdf").read_bytes(), b"%PDF old")
        self.assertEqual(json.loads((self.z / "data/cv_base.json").read_text()), {"name": "old"})
        self.assertIn("earlier CV is still in use", st["notice"])

    def test_a_new_cv_goes_on_without_asking_the_questions_again(self):
        dump(self.z / "data/answers.json", {})
        for then, reuse in (("same", True), ("new", False)):
            self.post(f"renew/zed?then={then}", b"%PDF new", "application/pdf")
            dump(self.z / "data/raw.json", {})
            self.start.reset_mock()
            with mock.patch.object(app, "print_cvs", return_value=True), mock.patch("radar.steps.apply_answers"):
                self.finish(0)
            self.assertEqual(self.start.call_args[0][:2], ("zed", "run"))
            self.assertEqual("--skip-scan" in self.start.call_args[0], reuse)


class SearchOrder(unittest.TestCase):
    """The whole search with stand-ins for every step: what may overlap does, and what needs an earlier result waits for it."""

    def run_it(self, fail=None, env=PERSONAL):
        from radar import __main__ as cli

        d = Path(tempfile.mkdtemp())
        for f, doc in (("data/profile.json", {}), ("data/shortlist.json", {}), ("data/top15.json", [{"id": "j1", "rank": 1}])):
            dump(d / f, doc)
        self.log, lock = [], threading.Lock()

        def step(name, result=None, secs=0.05):
            def go(*a, **k):
                label = " ".join([a[0], *a[2:]]) if name == "engine" else name
                with lock:
                    self.log.append("start " + label)
                time.sleep(secs)
                if label == fail:
                    sys.exit(label + " failed")
                with lock:
                    self.log.append("end " + label)
                return result

            return go

        fakes = {
            "radar.__main__.pdir_of": lambda n: d,
            "radar.__main__.engine": step("engine"),
            "radar.web_jobs.enabled": lambda: True,
            "radar.open_jobs.enabled": lambda: True,
            "radar.open_jobs.fetch": step("open", {"jobs": ["x"], "errors": []}),
            "radar.open_jobs.add_open_jobs": step("add open"),
            "radar.web_jobs.fetch_pages": step("web", "pages"),
            "radar.web_jobs.add_web_jobs": step("add web"),
            "radar.steps.classify": step("classify"),
            "radar.steps.name_roles": lambda p: None,
            "radar.steps.pick": step("pick"),
            "radar.steps.contacts": step("contacts"),
            "radar.people.find": step("people"),
            "radar.people.picks_of": lambda p: [],
        }
        with contextlib.ExitStack() as s:
            for k, v in fakes.items():
                s.enter_context(mock.patch(k, v))
            s.enter_context(mock.patch.dict("os.environ", {"RADAR_CONTACTS": "", "RADAR_LINKEDIN": "", **env}))
            s.enter_context(contextlib.redirect_stdout(io.StringIO()))
            cli.cmd_run(mock.Mock(name="x", skip_scan=False, no_web=False, no_people=False, contacts=True))
        return self.log.index

    def test_independent_steps_overlap_and_the_rest_wait(self):
        at = self.run_it()
        overlap = lambda a, b: at("start " + a) < at("end " + b) and at("start " + b) < at("end " + a)  # noqa: E731
        self.assertTrue(overlap("fetch_jobs.py", "web") and overlap("fetch_jobs.py", "open"))
        self.assertTrue(overlap("cv_render.py", "people") and overlap("cv_render.py", "contacts"))
        for first, then in (
            ("fetch_jobs.py", "add open"),
            ("open", "add open"),
            ("add open", "add web"),
            ("fetch_jobs.py", "add web"),
            ("web", "add web"),
            ("add web", "build.py --candidates"),
            ("pick", "cv_render.py"),
            ("pick", "people"),
            ("contacts", "outreach_render.py"),
            ("people", "build.py"),
            ("cv_render.py", "build.py"),
        ):
            self.assertLess(at("end " + first), at("start " + then), f"{first} before {then}")

    def test_by_default_linkedin_and_people_are_never_searched(self):
        self.run_it(env={})
        ran = " ".join(self.log)
        for never in ("fetch_jobs.py", "people", "contacts", "outreach_render.py"):
            self.assertNotIn(never, ran)
        self.assertIn("end add open", self.log)
        self.assertIn("end site.py", self.log)

    def test_a_failed_step_still_stops_the_search(self):
        with self.assertRaises(SystemExit):
            self.run_it(fail="cv_render.py")
        self.assertIn("end people", self.log)  # the others finish, so what they found is kept
        self.assertNotIn("start enrich_site.py", self.log)


if __name__ == "__main__":
    unittest.main()
