"""One test per bug the CV pool has exposed, so none comes back unnoticed.  Run: python tests/test_regressions.py

Add a test here whenever check_tailoring.py reports something BROKEN, before fixing it.
"""

import re
import sys
import tempfile
import unittest
from pathlib import Path

import fitz

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "engine"))
import cvdoc  # noqa: E402


def cv_units(name):
    return cvdoc.units(str(HERE / "cvs" / f"{name}.pdf"))


def reverse_lists(name):
    """Tailor a pool CV by reversing every bullet list. Returns (units, original page, tailored page)."""
    pdf = str(HERE / "cvs" / f"{name}.pdf")
    U = cvdoc.units(pdf)
    orders = {k: [i["id"] for i in reversed(L["items"])] for k, L in U["lists"].items()}
    out = str(Path(tempfile.mkdtemp()) / "out.pdf")
    ok, why, _, kept = cvdoc.tailor(pdf, U, {}, orders, out)
    assert ok and kept == orders, f"{name}: {why}"
    return U, fitz.open(pdf)[0], fitz.open(out)[0]


def typed(lines):
    """Units of a one-page PDF with these (x, y, text) lines."""
    doc = fitz.open()
    page = doc.new_page()
    page.insert_font(fontname="A", fontfile="C:/Windows/Fonts/arial.ttf") if Path("C:/Windows/Fonts/arial.ttf").exists() else None
    for x, y, text in lines:
        page.insert_text((x, y), text, fontname="A" if page.get_fonts() else "helv", fontsize=10)
    pdf = str(Path(tempfile.mkdtemp()) / "typed.pdf")
    doc.save(pdf)
    return cvdoc.units(pdf)


def dots(page):
    return sum(1 for d in page.get_drawings() if d["rect"].width < 6 and d["rect"].height < 6)


def ink_height(page, clip, z=10):
    pix = page.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip, colorspace=fitz.csGRAY)
    rows = [y for y in range(pix.height) if any(pix.pixel(x, y)[0] < 128 for x in range(pix.width))]
    return (max(rows) - min(rows) + 1) / z if rows else 0


def links(page):
    return sorted((l["uri"], page.get_textbox(l["from"]).strip()) for l in page.get_links())


class Regressions(unittest.TestCase):
    def test_drawn_bullets_are_moved_not_duplicated(self):
        for cv in ("it_chef", "ca_teacher", "ch_hotel", "nl_developer"):
            with self.subTest(cv):
                _, a, b = reverse_lists(cv)
                self.assertEqual(dots(a), dots(b))

    def test_hollow_bullets_are_recognised_and_not_duplicated(self):
        U, a, b = reverse_lists("gr_architect")
        self.assertEqual(len(U["lists"]), 2)
        self.assertEqual(dots(a), dots(b))

    def test_word_symbol_bullets_keep_their_size(self):
        for cv in ("es_admin", "fr_engineer"):
            with self.subTest(cv):
                U, a, b = reverse_lists(cv)
                box = U["lists"]["L0"]["items"][0]["marker"]["rect"]
                self.assertAlmostEqual(ink_height(a, box), ink_height(b, box), delta=0.4)

    def test_links_move_with_their_words(self):
        _, a, b = reverse_lists("fr_engineer")
        self.assertEqual(len(links(a)), 2)
        self.assertEqual(links(a), links(b))

    def test_copied_text_keeps_its_characters(self):
        _, a, b = reverse_lists("fr_engineer")  # "(" used to copy out as an Arabic ornament
        self.assertEqual(sorted("".join(a.get_text().split())), sorted("".join(b.get_text().split())))

    def test_unusual_bullets_are_recognised(self):
        for cv in ("pl_logistics", "jp_designer"):  # › and ・
            with self.subTest(cv):
                self.assertEqual(len(cv_units(cv)["lists"]), 2)

    def test_job_headers_and_publications_are_never_edited(self):
        for cv, text in (("us_mechanic", "Wheeled Vehicle Mechanic"), ("us_professor", "Rainfall timing")):
            with self.subTest(cv):
                hit = [i for i in cv_units(cv)["all"] if text in i["text"]]
                self.assertTrue(hit)
                self.assertFalse([i["text"] for i in hit if i["editable"]])

    def test_nested_word_bullets_stay_separate_points(self):
        U = cv_units("us_mechanic")  # "o" sub-bullets used to be read as one paragraph and mixed together
        lists = [[i["text"] for i in L["items"]] for L in U["lists"].values()]
        self.assertIn(["Preventive service every 25,000 miles", "Brake, clutch and transmission repair", "Roadside calls within 100 miles"], lists)

    def test_sidebar_text_does_not_split_a_list(self):
        self.assertEqual([len(L["items"]) for L in cv_units("pl_logistics")["lists"].values()], [3, 2])

    def test_short_lines_without_bullets_are_not_one_paragraph(self):
        U = typed(
            [
                (60, 60, "Mechanic with twelve years on trucks and heavy equipment, used to working alone on roads."),
                (60, 100, "Forklift operator licence class B"),
                (60, 114, "Commercial driver licence class A"),
                (60, 128, "First aid at work certificate"),
            ]
        )
        self.assertEqual(len(U["all"]), 4)

    def test_wrapped_paragraph_stays_one_piece(self):
        U = typed(
            [
                (60, 100, "Mechanic with twelve years on trucks and heavy equipment, used to working alone on"),
                (60, 114, "Road calls and to keeping clear service records for every vehicle in the whole fleet"),
                (60, 128, "and the depot."),
            ]
        )
        self.assertEqual(len(U["all"]), 1)

    def test_point_with_sub_points_is_not_moved_away_from_them(self):
        U = typed(
            [(60, 100, "•  Trained new hires"), (60, 114, "•  Maintained a fleet:"), (90, 128, "•  Brakes"), (90, 142, "•  Engines"), (60, 156, "•  Cut costs")]
        )
        for L in U["lists"].values():
            texts = [i["text"] for i in L["items"]]
            self.assertFalse("Maintained a fleet:" in texts and len(texts) > 1, texts)

    def test_amounts_are_never_split_at_their_comma(self):
        U = typed([(60, 100, "•  Teaching Grant, Example University, $12,000"), (60, 114, "•  Early Career Award")])
        it = U["items"][0]
        for broken in ("000, $12, Example University, Teaching Grant", "Example University, Teaching Grant, $12, 000"):
            kept, _, _ = cvdoc.check(U, [{"id": it["id"], "text": broken}], [], it["text"])
            self.assertEqual(kept, {}, broken)

    def test_no_break_spaces_are_read_as_spaces(self):
        U = typed([(60, 100, "•  Trained\u00a0new\u00a0hires")])
        self.assertEqual(U["items"][0]["text"], "Trained new hires")

    def test_arabic_is_never_edited(self):
        hit = [i["text"] for i in cv_units("ae_accountant")["items"] if re.search(r"[؀-ۿ]", i["text"])]
        self.assertFalse(hit)


if __name__ == "__main__":
    unittest.main()
