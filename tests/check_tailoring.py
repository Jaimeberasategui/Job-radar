"""Stress-test in-place tailoring on every CV in tests/cvs (and any PDFs you pass).

  python tests/check_tailoring.py [more.pdf ...]   -> tests/out/<name>.pdf and <name>.png (original | tailored)

For each CV it reverses every bullet list, reverses every skills line, and rewords the summary lightly (swaps two
clauses joined by "and"/"y"/"et"/"und"/"e"). Then it checks the result: same page count, every piece of text still
there, nothing moved outside its block. Look at the PNGs: the two halves should look identical except for order.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
import fitz  # noqa: E402
from cvdoc import SEP_RX, check, summary, tailor, units  # noqa: E402

OUT = ROOT / "tests" / "out"


def light_rewrite(text):
    """Swap the two halves of the first 'A and B' inside a sentence: same words, new wording."""
    m = re.search(r"(\b[\w-]+(?: [\w-]+){0,3}) (and|y|et|und|e) ([\w-]+(?: [\w-]+){0,3}\b)", text)
    if not m:
        return None
    return text[:m.start()] + f"{m.group(3)} {m.group(2)} {m.group(1)}" + text[m.end():]


def run(pdf):
    U = units(pdf)
    rows = summary(U)
    edits, orders = [], []
    for lid, L in U["lists"].items():
        if len(L["items"]) > 1:
            orders.append({"list": lid, "ids": [i["id"] for i in reversed(L["items"])]})
    for r in rows:
        parts = [p for p in re.split(SEP_RX, r["text"]) if p.strip()]
        if len(parts) >= 4 and len(r["text"]) < 200 and ":" not in r["text"][:2]:
            lead = re.match(r"^[^:|·]{1,20}:\s*", r["text"])
            body = r["text"][lead.end():] if lead else r["text"]
            sep = " | " if "|" in body else " · " if "·" in body else ", "
            items = [p.strip() for p in body.split(sep.strip()) if p.strip()]
            edits.append({"id": r["id"], "text": (lead.group(0) if lead else "") + sep.join(reversed(items))})
    para = next((r for r in rows if not r["list"] and r["lines"] >= 2), None)
    if para and light_rewrite(para["text"]):
        edits.append({"id": para["id"], "text": light_rewrite(para["text"])})
    cv_text = " ".join(it["text"] for it in U["all"])
    ok_e, ok_o, notes = check(U, edits, orders, cv_text)
    OUT.mkdir(exist_ok=True)
    out = OUT / (Path(pdf).stem + ".pdf")
    ok, why, kept_e, kept_o = tailor(pdf, U, ok_e, ok_o, str(out))
    status = "OK " if ok else "FAIL"
    print(f"{status} {Path(pdf).stem:16} lists reordered {len(kept_o)}/{len(orders)}, edits {len(kept_e)}/{len(edits)}"
          + (f" | {'; '.join(notes + why)}" if notes or why else ""))
    if ok:
        from PIL import Image
        a, b = fitz.open(pdf)[0].get_pixmap(dpi=70), fitz.open(out)[0].get_pixmap(dpi=70)
        ia = Image.frombytes("RGB", (a.width, a.height), a.samples)
        ib = Image.frombytes("RGB", (b.width, b.height), b.samples)
        c = Image.new("RGB", (ia.width * 2 + 12, ia.height), "white")
        c.paste(ia, (0, 0))
        c.paste(ib, (ia.width + 12, 0))
        c.save(OUT / (Path(pdf).stem + ".png"))
    return ok


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    files = sorted((ROOT / "tests" / "cvs").glob("*.pdf")) + [Path(p) for p in sys.argv[1:]]
    results = [run(str(f)) for f in files]
    print(f"\n{sum(results)}/{len(results)} tailored faithfully")
