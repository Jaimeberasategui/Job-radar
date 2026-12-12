"""Paths and helpers shared by every engine script.

Pick the person with `--person <slug>` (or env RADAR_PERSON). Layout:
  job-radar/engine/            code (this folder)
  job-radar/shared/            company-level caches every person reuses: companies, growth, offices, munis, salary
  job-radar/shared/assets/     map outlines (geo/) and company logos (logos/)
  job-radar/people/<slug>/     cv.pdf, data/ (profile.json, cv_base.json, raw.json, top15.json, outreach.json ...),
                               site/ (the published page), output/ (PDF CVs and Outreach.md)
"""
import json
import os
import shutil
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent


def load_env(path=ROOT / ".env"):
    """Read KEY=value lines from .env into the environment (values already set win)."""
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()
ENGINE, SHARED, WEB = ROOT / "engine", ROOT / "shared", ROOT / "web"
ASSETS = SHARED / "assets"


def _person():
    if "--person" in sys.argv:
        i = sys.argv.index("--person")
        slug = sys.argv[i + 1]
        del sys.argv[i:i + 2]
        return slug
    return os.environ.get("RADAR_PERSON")


PERSON = _person()
if not PERSON:
    sys.exit("Say whose radar: --person <slug> (a folder in job-radar/people/)")
PDIR = ROOT / "people" / PERSON
DATA, SITE, OUT = PDIR / "data", PDIR / "site", PDIR / "output"
for d in (DATA, SITE, OUT):
    d.mkdir(parents=True, exist_ok=True)


def treg_bin():
    if os.environ.get("TREG_BIN"):
        return os.environ["TREG_BIN"]
    found = shutil.which("treg")
    if found:
        return found
    for c in (Path.home() / ".local" / "bin" / "treg.exe", Path.home() / ".local" / "bin" / "treg"):
        if c.exists():
            return str(c)
    sys.exit("treg CLI not found. Install it (curl -fsSL https://treg.to/install.sh | sh), run `treg login`, or set TREG_BIN in .env.")


def load(path, default=None):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(path, obj, compact=False):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, **({"separators": (",", ":")} if compact else {"indent": 1})),
                          encoding="utf-8")


def profile():
    p = load(DATA / "profile.json")
    if not p:
        sys.exit(f"Missing {DATA / 'profile.json'}: write it from the CV first (see SKILL.md, step 2).")
    return p
