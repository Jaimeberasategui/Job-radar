"""Stress-test in-place tailoring on every CV in tests/cvs (and any PDFs you pass).

  python tests/check_tailoring.py [more.pdf ...]   -> tests/out/<name>.pdf and <name>.png (original | tailored)
  python tests/check_tailoring.py --save           -> also records the results in tests/baseline.json

Every run is compared with the baseline, and a CV that does worse than before is reported as REGRESSED.

For each CV it reverses every bullet list, reverses every skills line, and rewords the summary lightly (swaps two
clauses joined by "and"/"y"/"et"/"und"/"e"). Then it checks the result: same page count, every piece of text still
there, not one pixel changed outside the edited blocks on any page, and every link still on its own words.
A CV passes only if it was tailored and all of that holds. "Left as is" means the editor chose not to touch it, which
is safe but not useful. Look at the PNGs too: the two halves should look identical except for order.
"""

import json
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
    m = re.search(r"(\b[\w-]+(?: [\w-]+){0,3}) (and|y|et|und|e|i|και|і|та) ([\w-]+(?: [\w-]+){0,3}\b)", text)
    if not m:
        return None
    return text[: m.start()] + f"{m.group(3)} {m.group(2)} {m.group(1)}" + text[m.end() :]


def links(doc):
    return sorted((p.number, l.get("uri", ""), re.sub(r"\\W+", "", p.get_textbox(l["from"]))) for p in doc for l in p.get_links())


def damage(pdf, out, U, edits, orders):
    """What changed that shouldn't have: pixels outside the edited blocks, or links that moved off their words."""
    from PIL import Image, ImageChops, ImageDraw

    a, b, bad = fitz.open(pdf), fitz.open(out), []
    blocks = [L["items"] for k, L in U["lists"].items() if k in orders or any(i["id"] in edits for i in L["items"])]
    blocks += [[i] for i in U["items"] if i["id"] in edits]
    z = 2
    for pa, pb in zip(a, b):
        ia, ib = [Image.frombytes("RGB", (x.width, x.height), x.samples) for x in (p.get_pixmap(matrix=fitz.Matrix(z, z), annots=False) for p in (pa, pb))]
        diff = ImageChops.difference(ia, ib).convert("L").point(lambda v: 255 if v > 40 else 0)
        draw = ImageDraw.Draw(diff)
        for its in blocks:
            ls = [l for i in its if i["page"] == pa.number for l in i["lines"]]
            if not ls:
                continue
            x0 = min([l["x0"] for l in ls] + [i["marker"]["rect"].x0 for i in its if i["marker"]])
            x1 = max([l["x1"] for l in ls] + [i["right"] for i in its])
            draw.rectangle([z * v for v in (x0 - 2, min(l["y"] - l["size"] * 1.1 for l in ls), x1 + 3, max(l["y"] + l["size"] * 0.4 for l in ls))], fill=0)
        for its in blocks:  # the bullets themselves: same amount of ink, so same size, shape and number
            mk = [i for i in its if i["marker"] and i["page"] == pa.number]
            if mk:
                box = (
                    int(z * min(i["marker"]["rect"].x0 for i in mk)) - 2,
                    int(z * (min(i["lines"][0]["y"] for i in mk) - mk[0]["size"])),
                    int(z * min(min(i["text_x"] for i in mk) - 2, max(i["marker"]["rect"].x1 for i in mk) + 1)),
                    int(z * (max(i["lines"][-1]["y"] for i in mk) + mk[0]["size"] * 0.4)),
                )
                ink = [
                    sum(255 - v for v in m.crop(box).convert("L").getdata())
                    - (255 - m.convert("L").getpixel((box[0], box[1]))) * (box[2] - box[0]) * (box[3] - box[1])
                    for m in (ia, ib)
                ]
                if abs(ink[0] - ink[1]) > 0.12 * abs(ink[0]):
                    bad.append(f"bullets look different near '{mk[0]['text'][:25]}' (ink {ink[0]} -> {ink[1]})")
        if diff.getbbox():
            bad.append(f"page {pa.number + 1} changed outside the edited blocks near {[v // z for v in diff.getbbox()]}")
    if links(a) != links(b):
        bad.append(f"links changed: {links(a)} -> {links(b)}")
    return bad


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
            body = r["text"][lead.end() :] if lead else r["text"]
            sep = " | " if "|" in body else " · " if "·" in body else ", "
            items = [p.strip() for p in re.split(SEP_RX, body) if p.strip()]
            edits.append({"id": r["id"], "text": (lead.group(0) if lead else "") + sep.join(reversed(items))})
    para = next((r for r in rows if not r["list"] and r["lines"] >= 2), None)
    if para and light_rewrite(para["text"]):
        edits.append({"id": para["id"], "text": light_rewrite(para["text"])})
    cv_text = " ".join(it["text"] for it in U["all"])
    ok_e, ok_o, notes = check(U, edits, orders, cv_text)
    OUT.mkdir(exist_ok=True)
    out = OUT / (Path(pdf).stem + ".pdf")
    ok, why, kept_e, kept_o = tailor(pdf, U, ok_e, ok_o, str(out))
    bad = damage(pdf, out, U, kept_e, kept_o) if ok else []
    status = "BROKEN " if bad else "OK     " if ok else "as is  "
    why = why + bad
    print(
        f"{status} {Path(pdf).stem:16} lists reordered {len(kept_o)}/{len(orders)}, edits {len(kept_e)}/{len(edits)}"
        + (f" | {'; '.join(notes + why)}" if notes or why else "")
    )
    if ok:
        from PIL import Image

        pairs = [
            [Image.frombytes("RGB", (x.width, x.height), x.samples) for x in (p.get_pixmap(dpi=90), q.get_pixmap(dpi=90))]
            for p, q in zip(fitz.open(pdf), fitz.open(out))
        ]
        w, h = pairs[0][0].size
        c = Image.new("RGB", (w * 2 + 12, (h + 12) * len(pairs)), "gray")
        for n, (ia, ib) in enumerate(pairs):
            c.paste(ia, (0, n * (h + 12)))
            c.paste(ib, (w + 12, n * (h + 12)))
        c.save(OUT / (Path(pdf).stem + ".png"))
    return {"status": "broken" if bad else "ok" if ok else "as is", "lists": len(kept_o), "edits": len(kept_e)}


BASELINE = ROOT / "tests" / "baseline.json"
RANK = {"broken": 0, "as is": 1, "ok": 2}


def worse(now, was):
    """Something this CV used to get right and no longer does."""
    return RANK[now["status"]] < RANK[was["status"]] or now["lists"] < was["lists"] or now["edits"] < was["edits"]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    pool = sorted((ROOT / "tests" / "cvs").glob("*.pdf"))
    results = {f.stem: run(str(f)) for f in pool}
    mine = [run(p) for p in sys.argv[1:] if p != "--save"]  # CVs passed by hand are checked but never recorded
    every = [r["status"] for r in [*results.values(), *mine]]
    print(f"\n{every.count('ok')} tailored faithfully, {every.count('as is')} left as is, {every.count('broken')} broken")
    was = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    regressed = [n for n in was if n not in results or worse(results[n], was[n])]
    for n in regressed:
        print(f"REGRESSED {n}: was {was[n]}, now {results.get(n, 'missing')}")
    if "--save" in sys.argv and not regressed and "broken" not in every:
        BASELINE.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
        print("baseline saved")
    sys.exit(1 if regressed or "broken" in every else 0)
