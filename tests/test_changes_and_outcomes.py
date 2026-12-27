"""The "what changed" record and the application tracker.  Run: python tests/test_changes_and_outcomes.py"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "engine"))
sys.path.insert(0, str(HERE.parent))
import cvdoc  # noqa: E402

from radar import app, outcomes  # noqa: E402


def pool(name):
    return cvdoc.units(str(HERE / "cvs" / f"{name}.pdf"))


def a_list(U):
    lid, L = next((k, L) for k, L in U["lists"].items() if len(L["items"]) >= 3)
    return lid, [i["id"] for i in L["items"]]


class WhatChanged(unittest.TestCase):
    def setUp(self):
        self.U = pool("us_sales")
        self.lid, self.ids = a_list(self.U)
        self.text = {i["id"]: i["text"] for i in self.U["items"]}

    def test_each_change_names_its_line_section_and_reason(self):
        i = self.ids[0]
        ch = cvdoc.describe(self.U, {i: "New words"}, {self.lid: self.ids[::-1]}, {i: "The posting asks for X"})
        rw = ch["reworded"][0]
        self.assertEqual((rw["before"], rw["after"], rw["why"]), (self.text[i], "New words", "The posting asks for X"))
        self.assertTrue(rw["section"], "a reworded line should say which heading it sits under")
        ro = ch["reordered"][0]
        self.assertEqual(ro["before"], [self.text[x] for x in self.ids])
        self.assertEqual(ro["after"], [self.text[x] for x in self.ids[::-1]])

    def test_suggestions_not_made_are_listed_in_plain_words(self):
        i, j = self.ids[0], self.ids[1]
        notes = [
            f"{i}: kept original (numbers changed: 30%)",
            f"{j}: kept as in the original (something odd)",
            f"{self.lid}: order kept (not a reordering of the same bullets)",
            f"{i}: kept original (dup)",
        ]
        lo = cvdoc.describe(self.U, {}, {}, notes=notes)["left_out"]
        self.assertEqual(
            [x["reason"] for x in lo],
            ["it would have changed a number", "the result didn't match your CV exactly", "it wasn't a reordering of the same points"],
        )
        self.assertEqual(lo[0]["before"], self.text[i])
        self.assertTrue(lo[2]["list"], "a list left as it was is named by its heading or first point")

    def test_a_change_that_was_made_is_not_also_listed_as_left_out(self):
        i = self.ids[0]
        ch = cvdoc.describe(self.U, {i: "New words"}, {}, notes=[f"{i}: kept original (numbers changed)"])
        self.assertEqual(ch["left_out"], [])


class SavedChanges(unittest.TestCase):
    """Saved edits point at line ids. If the CV is read differently later, ids can point at other lines."""

    def setUp(self):
        self.U = pool("us_sales")
        self.lid, self.ids = a_list(self.U)
        self.text = {i["id"]: i["text"] for i in self.U["items"]}

    def test_an_edit_whose_line_moved_is_dropped(self):
        i = self.ids[0]
        tail = {"pdf_edits": {i: "x"}, "pdf_before": {i: "a different line"}}
        edits, _, notes = cvdoc.still_valid(self.U, tail)
        self.assertEqual(edits, {})
        self.assertIn("read again", notes[0])

    def test_an_edit_on_the_same_line_is_kept(self):
        i = self.ids[0]
        new = self.text[i].replace(" ", "  ", 1)
        edits, _, _ = cvdoc.still_valid(self.U, {"pdf_edits": {i: new}, "pdf_before": {i: self.text[i]}})
        self.assertEqual(edits, {i: new})

    def test_an_order_for_a_list_that_changed_is_dropped(self):
        tail = {"pdf_edits": {}, "pdf_orders": {self.lid: self.ids[::-1] + ["u999"]}}
        _, orders, notes = cvdoc.still_valid(self.U, tail)
        self.assertEqual(orders, {})
        _, orders, _ = cvdoc.still_valid(self.U, {"pdf_edits": {}, "pdf_orders": {self.lid: self.ids[::-1]}})
        self.assertEqual(orders, {self.lid: self.ids[::-1]})

    def test_older_saves_are_checked_against_the_fact_rules_again(self):
        i = self.ids[0]
        edits, _, _ = cvdoc.still_valid(self.U, {"pdf_edits": {i: "Grew revenue 900% at Acme Galactic"}})
        self.assertEqual(edits, {})


class Outcomes(unittest.TestCase):
    def test_later_stages_count_the_earlier_ones(self):
        tr = {
            "a": {"status": "interview"},
            "b": {"status": "rejected"},
            "c": {"status": "interested"},
            "d": {"status": "rejected", "hist": {"applied": "2026-12-01", "replied": "2026-12-03"}},
        }
        s = outcomes.summary(tr)["all"]
        self.assertEqual(s, {"applied": 3, "replied": 2, "interview": 1, "offer": 0})

    def test_tailored_and_picks_are_split(self):
        top = [{"id": "a", "tailor": True, "changes": {"reworded": [{}], "reordered": []}}, {"id": "b", "tailor": False}]
        tr = {"a": {"status": "replied"}, "b": {"status": "applied"}, "z": {"status": "applied", "cv": "standard"}}
        g = outcomes.summary(tr, top)["groups"]
        self.assertEqual(g["tailored CV"]["applied"], 1)
        self.assertEqual(g["standard CV"]["applied"], 2)
        self.assertEqual(g["15 picks"]["applied"], 2)
        self.assertEqual(g["other roles"]["applied"], 1)


class TrackerApi(unittest.TestCase):
    """The page saves its tracker to people/<name>/data/tracker.json through the local app."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.old = app.PEOPLE
        app.PEOPLE = cls.tmp
        (cls.tmp / "zed" / "data").mkdir(parents=True)
        cls.srv = app.http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/api/tracker/"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        app.PEOPLE = cls.old

    def call(self, slug, data=None, ctype="application/json"):
        req = urllib.request.Request(
            self.url + slug, data=None if data is None else json.dumps(data).encode(), headers={"Content-Type": ctype} if data is not None else {}
        )
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_newer_record_wins_and_unknown_fields_are_dropped(self):
        self.call("zed", {"j1": {"status": "applied", "updated": "2026-12-02", "junk": 1}})
        self.call("zed", {"j1": {"status": "interested", "updated": "2026-12-01"}})
        code, got = self.call("zed")
        self.assertEqual(code, 200)
        self.assertEqual(got["tracker"]["j1"], {"status": "applied", "updated": "2026-12-02"})

    def test_bad_requests_are_refused(self):
        self.assertEqual(self.call("zed", {"j": {}}, ctype="text/plain")[0], 400)
        self.assertEqual(self.call("zed", ["not", "an", "object"])[0], 400)
        self.assertEqual(self.call("nobody", {"j": {}})[0], 404)
        self.assertEqual(self.call("..%2F..", {"j": {}})[0], 404)


if __name__ == "__main__":
    unittest.main()
