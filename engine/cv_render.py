"""Render CVs in the person's OWN layout from data/cv_base.json (+ tailoring in data/top15.json).

  python -I cv_render.py --person <slug>

cv_base.json is a structured, word-for-word copy of the person's CV: style (font, page size, sizes, margins),
name, contact, and sections of four kinds, in the CV's own order:
  text     {id, title, text}
  entries  {id, title, entries: [{id, left, right, sub?, sub_right?, sub_style: bold|bolditalic|italic, bullets: [str | {text, right}]}]}
  leads    {id, title, items: [{id, lead, text}]}          (bold lead-in, then text; <i> allowed)
  labels   {id, title, items: [{id, label, text}]}
Tailored CVs are normally the person's own cv.pdf edited in place (engine/cvdoc.py): a top-15 entry's "tailoring" is
{pdf_edits: {piece_id: text}, pdf_orders: {list_id: [piece ids]}}, so fonts, layout and graphics stay exactly as they are.
When the PDF has no usable text layer (a scan), the older route is used: cv_base.json re-rendered with
"tailoring": {objective?, bullets?: {entry_id: [...]}, further_order?: [item ids], skills?: str}.
Writes site/cv/base.html, site/cv/<bucket>-<rank>-<company>.html and PDFs in output/cv/ (Chrome, Chromium or Edge, headless; set BROWSER_BIN to choose).
"""

import copy
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cvdoc  # noqa: E402
import past  # noqa: E402
from common import DATA, OUT, PDIR, SITE, load, save  # noqa: E402

CVDIR, PDFDIR = SITE / "cv", OUT / "cv"


from browser import find_browser  # noqa: E402

EDGE = find_browser()
TEXT_SECTIONS = ("objective", "profile", "summary")


def esc(s):
    s = html.escape(str(s or ""), quote=False)
    return re.sub(r"&lt;(/?)(i|b|em|strong)&gt;", r"<\1\2>", s)  # simple emphasis the CV itself uses


def slug(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")[:60]


def css(st):
    return f"""@page{{size:{st.get("page", "A4")};margin:{st.get("margin", "10mm 13mm")}}}
*{{box-sizing:border-box}}
body{{margin:0;font:{st.get("size_pt", 9)}pt/{st.get("line", 1.25)} {st.get("font", "Cambria, Georgia, serif")};color:#000;background:#fff}}
h1{{font-size:{st.get("name_pt", 16)}pt;font-weight:700;text-align:center;margin:0;line-height:1.15}}
.contact{{text-align:center;font-size:{st.get("contact_pt", 10)}pt;margin:1pt 0 12pt}}
a{{color:{st.get("link", "#0462C1")}}}
h2{{font-size:1em;font-weight:700;margin:9pt 0 4pt;padding-bottom:1pt;border-bottom:.75pt solid #000}}
p{{margin:0;text-align:justify}}
.row{{display:flex;justify-content:space-between;gap:12pt;font-weight:700}}
.row span:last-child{{text-align:right;white-space:nowrap}}
.sub{{display:flex;justify-content:space-between;gap:12pt}}
.sub span:last-child{{white-space:nowrap;font-weight:700}}
.bold{{font-weight:700}}.bolditalic{{font-weight:700;font-style:italic}}.italic{{font-style:italic}}
.entry{{margin:0 0 13pt}}
ul{{margin:3pt 0 0;padding-left:14pt}}
li{{text-align:justify;margin:0 0 1pt}}
li.r span.rt{{float:right;font-weight:700;white-space:nowrap;margin-left:12pt}}
.leads li,.labels li{{margin-bottom:1.5pt}}
@media screen{{body{{background:#e9e9e9}}.screen{{background:#fff;max-width:8.5in;margin:16px auto;padding:.45in .5in;box-shadow:0 1px 8px rgba(0,0,0,.15)}}}}
"""


def apply(base, tail):
    """Copy of base with only the allowed overrides."""
    cv = copy.deepcopy(base)
    if not tail:
        return cv
    for sec in cv["sections"]:
        if sec["type"] == "text" and sec["id"] in TEXT_SECTIONS and tail.get("objective"):
            sec["text"] = tail["objective"]
        if sec["type"] == "entries":
            for e in sec["entries"]:
                if e["id"] in (tail.get("bullets") or {}):
                    e["bullets"] = tail["bullets"][e["id"]]
        if sec["type"] == "leads" and tail.get("further_order"):
            order = {k: i for i, k in enumerate(tail["further_order"])}
            sec["items"].sort(key=lambda it: order.get(it["id"], 99))
        if sec["type"] == "labels" and tail.get("skills"):
            for it in sec["items"]:
                if it["id"] == "skills":
                    it["text"] = tail["skills"]
    return cv


def render(cv, title):
    st = cv.get("style", {})
    contact = " | ".join(f'<a href="{html.escape(c["href"])}">{esc(c["text"])}</a>' if c.get("href") else esc(c["text"]) for c in cv["contact"])
    out = [
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{esc(title)}</title>'
        f'<style>{css(st)}</style></head><body><div class="screen"><h1>{esc(cv["name"])}</h1><div class="contact">{contact}</div>'
    ]
    for sec in cv["sections"]:
        out.append(f"<h2>{esc(sec['title'])}</h2>")
        if sec["type"] == "text":
            out.append(f"<p>{esc(sec['text'])}</p>")
        elif sec["type"] == "entries":
            for e in sec["entries"]:
                out.append(f'<div class="entry"><div class="row"><span>{esc(e["left"])}</span><span>{esc(e.get("right", ""))}</span></div>')
                if e.get("sub"):
                    out.append(
                        f'<div class="sub"><span class="{e.get("sub_style", "italic")}">{esc(e["sub"])}</span><span>{esc(e.get("sub_right", ""))}</span></div>'
                    )
                lis = []
                for b in e.get("bullets", []):
                    if isinstance(b, dict):
                        lis.append(f'<li class="r"><span class="rt">{esc(b.get("right", ""))}</span>{esc(b["text"])}</li>')
                    else:
                        lis.append(f"<li>{esc(b)}</li>")
                out.append(f"<ul>{''.join(lis)}</ul></div>" if lis else "</div>")
        elif sec["type"] == "leads":
            out.append('<ul class="leads">' + "".join(f"<li><b>{esc(i['lead'])}</b>{esc(i['text'])}</li>" for i in sec["items"]) + "</ul>")
        elif sec["type"] == "labels":
            out.append('<ul class="labels">' + "".join(f"<li><b>{esc(i['label'])}</b> {esc(i['text'])}</li>" for i in sec["items"]) + "</ul>")
    out.append("</div></body></html>")
    return "".join(out)


def pdf(page, target):
    if not EDGE:
        return None
    if target.exists():
        target.unlink()
    subprocess.run(
        [
            str(EDGE),
            "--headless=new",
            "--disable-gpu",
            "--no-pdf-header-footer",
            *os.environ.get("BROWSER_ARGS", "").split(),  # what a server needs (Dockerfile)
            f"--user-data-dir={Path(tempfile.gettempdir()) / 'radar-cv-render'}",
            f"--print-to-pdf={target}",
            page.resolve().as_uri(),
        ],
        capture_output=True,
        timeout=120,
    )
    for _ in range(40):
        if target.exists() and target.stat().st_size > 1000:
            return target
        time.sleep(0.5)
    return None


def pages(p):
    try:
        return len(re.findall(rb"/Type\s*/Page[^s]", p.read_bytes()))
    except OSError:
        return 0


def make(t, U, src, who, base):
    """Print the CV for one pick and record what changed. t["off"]: ids of changes the person undid."""
    tail, std = t.get("tailoring") or {}, "cv/base.pdf"
    if not t.get("tailor"):
        t["cv"], t["pdf"], t["marked"], t["changes"] = std, None, None, None
        return
    name = f"{t['bucket']}-{t.get('rank')}-{slug(t['company'])}"
    # a job the person added may also be one of the picks: its file gets a name of its own
    added = f" (added {t['rank']})" if t["bucket"] == "own" else ""
    file = f"CV {who} - {slug(t['company'])} - {slug(t['title'])}{added}.pdf"
    if "pdf_edits" in tail:
        out, marked, dst = CVDIR / f"{name}.pdf", CVDIR / f"{name}-marked.pdf", PDFDIR / file
        for f in (out, marked, dst):
            f.unlink(missing_ok=True)
        E, O, stale = cvdoc.still_valid(U, tail)
        off = [i for i in t.get("off") or [] if i in E or i in O]
        on_e, on_o = {i: x for i, x in E.items() if i not in off}, {i: x for i, x in O.items() if i not in off}
        ok, notes, kept_e, kept_o = (False, [], {}, {}) if not (on_e or on_o) else cvdoc.tailor(src, U, on_e, on_o, str(out))
        for n in stale + notes:
            print(f"  {t['company']}: {n}")
        if off:  # keep every suggestion so it can be put back; one that didn't fit this combination counts as undone
            off += [i for i in [*on_e, *on_o] if i not in kept_e and i not in kept_o]
        else:
            E, O = kept_e, kept_o
        if not E and not O:
            t["cv"], t["pdf"], t["marked"], t["tailor"], t["changes"] = std, None, None, False, None
            print(f"SAME {name}: kept your standard CV")
            return
        why = {i: w for i, w in (tail.get("pdf_why") or {}).items() if i in E}
        was = {it["id"]: it["text"] for it in U["items"]}
        t["tailoring"] = {"pdf_edits": E, "pdf_orders": O, "pdf_before": {i: was[i] for i in E}, **({"pdf_why": why} if why else {})}
        t["off"] = off
        t["changes"] = cvdoc.describe(U, E, O, why, (t.get("check_notes") or []) + stale + notes, off)
        if ok:
            shutil.copyfile(out, dst)
            cvdoc.mark(str(out), str(marked), U, kept_e, kept_o)
            t["cv"], t["pdf"], t["marked"] = f"cv/{name}.pdf", str(dst), f"cv/{name}-marked.pdf"
            print(f"OK   {name} ({len(kept_e)} reworded, {len(kept_o)} lists reordered{f', {len(off)} undone' if off else ''})")
        else:
            t["cv"], t["pdf"], t["marked"] = std, None, None
            print(f"OWN  {name}: every change undone, your own CV")
        return
    t["marked"], t["changes"] = None, None
    if not EDGE:
        t["cv"], t["pdf"], t["tailor"] = std, None, False
        return
    page = CVDIR / f"{name}.html"
    page.write_text(render(apply(base, tail), f"CV {who} - {t['company']}"), encoding="utf-8")
    p = pdf(page, PDFDIR / file)
    t["cv"], t["pdf"] = f"cv/{name}.html", (str(p) if p else None)
    n = pages(p) if p else 0
    print(("OK  " if n == 1 else f"CHECK ({n} pages) " if p else "NO PDF ") + name)


def main():
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    base = load(DATA / "cv_base.json")
    top, own = load(DATA / "top15.json", []), load(DATA / "own.json", [])  # own: jobs the person added (radar/own_jobs.py)
    every = top + [o["pick"] for o in own]
    CVDIR.mkdir(parents=True, exist_ok=True)
    PDFDIR.mkdir(parents=True, exist_ok=True)
    who = re.sub(r"\s+", " ", base["name"]).title()
    src = PDIR / "cv.pdf"
    in_place = any("pdf_edits" in (t.get("tailoring") or {}) for t in every)
    if only:  # one CV again, after a change was undone or put back
        t = next((t for t in every if t["id"] == only), None)
        if not t:
            sys.exit(f"no pick with id {only}")
        shutil.copyfile(src, CVDIR / "base.pdf")
        make(t, cvdoc.units(src) if in_place else None, src, who, base)
        save(*((DATA / "top15.json", top) if t in top else (DATA / "own.json", own)))
        return
    old = list(PDFDIR.glob("*.pdf"))
    try:
        kept = past.keep(PDIR)
        if kept:
            print(f"KEPT your earlier picks and CVs in {kept}")
    except OSError as e:  # the search is paid for by now, so go on, but leave the earlier PDFs where they are
        print(f"  couldn't keep a copy of your earlier results ({e}); their PDFs stay in {PDFDIR}")
        old = []
    for f in list(CVDIR.glob("*.html")) + list(CVDIR.glob("*.pdf")) + old:
        f.unlink()
    # "your own CV" is always the file the person uploaded; adapted ones are that same file with a few pieces changed
    shutil.copyfile(src, CVDIR / "base.pdf")
    shutil.copyfile(src, PDFDIR / f"CV {who} - standard.pdf")
    print("STANDARD your own PDF")
    if not in_place and EDGE:  # a rebuilt copy, to check the CV was read right (and what older results are made from)
        (CVDIR / "base.html").write_text(render(base, f"CV {who}"), encoding="utf-8")
    U = cvdoc.units(src) if in_place else None
    for t in every:
        make(t, U, src, who, base)
    save(DATA / "top15.json", top)
    if own:
        save(DATA / "own.json", own)
    print(f"PDFs in {PDFDIR}")


if __name__ == "__main__":
    main()
