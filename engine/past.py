"""Earlier searches. A new search or a new CV replaces the results page and the printed CVs, so cv_render.py first keeps
them here:

  people/<slug>/past/<when>/   jobs.json, cv/ and logos/ (what the results page shows), info.json (the list of picks)
                       cvs/    the PDFs under their full names, as they were in output/cv/
"""

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

ID = r"\d{4}-\d{2}-\d{2}-\d{6}"


def _read(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def id_of(site, path):
    """When that search finished, on this computer's clock."""
    try:
        when = datetime.fromisoformat(site["updated"]).astimezone()
    except (KeyError, TypeError, ValueError):
        when = datetime.fromtimestamp(path.stat().st_mtime)
    return when.strftime("%Y-%m-%d-%H%M%S")


def _info(name, site):
    return {"id": name, "picks": [{"id": str(t["id"]), "company": t.get("company"), "title": t.get("title")} for t in site["top15"]]}


def latest(pdir):
    """The search on the results page now, in the same form as the kept ones."""
    path = pdir / "site" / "jobs.json"
    site = _read(path)
    return _info(id_of(site, path), site) if site and site.get("top15") else None


def keep(pdir):
    """Copy the results on the page, with their CVs. Returns the folder, or None when there is nothing new to keep.
    A search is kept once: after that its CVs may already have been printed again from another CV."""
    path = pdir / "site" / "jobs.json"
    site = _read(path)
    if not site or not site.get("top15"):
        return None
    dst = pdir / "past" / id_of(site, path)
    if dst.exists():
        return None
    tmp = dst.with_name("tmp-" + dst.name)  # renamed at the end, so a half-made copy is never taken for a kept search
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "cvs").mkdir(parents=True)
    shutil.copy2(path, tmp / "jobs.json")
    for sub in ("cv", "logos"):
        if (pdir / "site" / sub).is_dir():
            shutil.copytree(pdir / "site" / sub, tmp / sub)
    pdfs = pdir / "output" / "cv"
    named = {re.split(r"[\\/]", t["pdf"])[-1]: t.get("cv") for t in site["top15"] if t.get("pdf")}
    named.update({f.name: "cv/base.pdf" for f in pdfs.glob("* - standard.pdf")})
    for name, cv in named.items():
        if not (pdfs / name).is_file():
            continue
        shown = tmp / str(cv or "")
        try:  # the page's copy is the same file under a short name: don't store it twice
            if shown.suffix != ".pdf" or shown.read_bytes() != (pdfs / name).read_bytes():
                raise OSError
            os.link(shown, tmp / "cvs" / name)
        except OSError:
            shutil.copy2(pdfs / name, tmp / "cvs" / name)
    if (pdir / "output" / "Outreach.md").is_file():
        shutil.copy2(pdir / "output" / "Outreach.md", tmp / "Outreach.md")
    (tmp / "info.json").write_text(json.dumps(_info(dst.name, site), ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, dst)
    return dst


def searches(pdir):
    """The kept searches, newest first."""
    out = [_read(d / "info.json") for d in (pdir / "past").glob("*") if re.fullmatch(ID, d.name) and (d / "jobs.json").is_file()]
    return sorted((i for i in out if i), key=lambda i: i["id"], reverse=True)
