"""Assemble people/<slug>/site/ for publishing: the shared page (web/index.html), map outlines, and only the logos
this person's companies use. Run last:  python -I site.py --person <slug>
"""

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ASSETS, SITE, WEB  # noqa: E402

shutil.copy2(WEB / "index.html", SITE / "index.html")
if (SITE / "geo").exists():
    shutil.rmtree(SITE / "geo")
shutil.copytree(ASSETS / "geo", SITE / "geo")
shutil.copytree(WEB / "vendor", SITE / "vendor", dirs_exist_ok=True)
jobs = json.loads((SITE / "jobs.json").read_text(encoding="utf-8"))
used = {j["logo"] for j in jobs["jobs"] if j.get("logo")}
(SITE / "logos").mkdir(exist_ok=True)
for f in (SITE / "logos").glob("*.png"):
    if f"logos/{f.name}" not in used:
        f.unlink()
for rel in used:
    shutil.copy2(ASSETS / rel, SITE / rel)
files = [p for p in SITE.rglob("*") if p.is_file()]
print(f"site ready: {SITE} ({len(files)} files, {len(used)} logos)")
