"""People to reach out to, undoing CV changes, and updating a CV. No network, no Claude, no spend: python tests/test_people_and_cv_edits.py"""
import json
import sys
import tempfile
import threading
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
from radar import app, llm, people  # noqa: E402

TODAY = date(2026, 12, 1)
PICK = {"id": "j1", "company": "Acme", "title": "Analyst", "domain": "acme.com", "titles": ["Analyst"], "country": "Spain", "peers": ["peer.com"]}


def row(name, site, start, past=(), url="https://www.linkedin.com/in/x"):
    return {"crustdata_person_id": name, "basic_profile": {"name": name, "location": {"country": "Spain"}},
            "social_handles": {"professional_network_identifier": {"profile_url": url}},
            "experience": {"employment_details": {"current": [{"name": site.split(".")[0], "title": "Analyst", "company_website": site,
                                                              "start_date": start}], "past": list(past)}}}


def dump(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


class WhoIsFound(unittest.TestCase):
    def look(self, answer, usd=1.0, pick=PICK):
        self.asked = []

        def call(endpoint, body):
            kind = "joined" if "acme.com" in json.dumps(body) else "similar" if "peer.com" in json.dumps(body) else "role"
            self.asked.append(kind)
            rows = answer.get(kind, [])
            return {"profiles": rows}, .009 * len(rows), {}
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
        self.assertEqual(self.look({}, usd=.01), (None, []))
        self.assertEqual(self.asked, [])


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
        miss = {"output": {"email": None}, "_treg": {"stopped_before": {"estimated_cost_usd": .0195},
                                                     "paid_retry": {"headers": {"X-Treg-Route-Exclude": "a,b"}}}}
        self.assertEqual(self.find(miss)["email_paid"], .0195)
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
        self.t = {"id": "j", "bucket": "spain", "rank": 1, "company": "Acme", "title": "Analyst", "tailor": True, "tailoring": {
            "pdf_edits": {long["id"]: " ".join(words[:-2] + [words[-1]])}, "pdf_orders": {lid: ids[::-1]},
            "pdf_before": {long["id"]: long["text"]}, "pdf_why": {long["id"]: "Shorter."}}}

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
        fills = lambda f: sum(1 for p in fitz.open(f) for d in p.get_drawings() if d.get("fill") and abs(d["fill"][2] - .2) < .02 and d["fill"][0] > .98)  # noqa: E731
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
        for p in (mock.patch.object(app, "PEOPLE", self.d), mock.patch.object(app, "start", self.start), mock.patch.dict(app.JOBS, clear=True)):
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
        app.JOBS["zed"] = {"proc": mock.Mock(poll=lambda: code, returncode=code), "lines": ["ValueError: bad"], "kind": "init", "started": 0}
        app._pump("zed", mock.Mock(stdout=[], wait=lambda: code), "init")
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


if __name__ == "__main__":
    unittest.main()
