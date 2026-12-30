"""radar: a job-search assistant you run on your own computer, from your own CV.

  python -m radar app                                  the easy way: open the app in your browser
  python -m radar init  <name> --cv path/to/cv.pdf   read the CV, set up the search, render your CV to check
  python -m radar run   <name> [--contacts]           scan, research, pick 15, tailor CVs, build the site
  python -m radar more  <name>                        read the next matches of the last search and show more roles
  python -m radar serve <name> [--port 8770]          open your results at http://localhost:8770
  python -m radar outcomes <name>                     replies, interviews and offers from your tracker
  python -m radar app --accounts                       several people use it: they sign in and see only their own results
  python -m radar invite [how many]                   links for people to make an account
  python -m radar check                               check keys and tools

<name> is a short folder name for the person, e.g. "alex". Everything for them lives in people/<name>/.
"""

import argparse
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "engine"
sys.path.insert(0, str(ENGINE))
import switches  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def engine(script, person, *args):
    print(f"\n> {script} {' '.join(args)}")
    r = subprocess.run([sys.executable, str(ENGINE / script), "--person", person, *args], cwd=ROOT)
    if r.returncode:
        sys.exit(f"{script} failed (exit {r.returncode}). Fix the message above and run again; finished steps are kept.")


def together(*jobs):
    """Run these at the same time and return their results. All of them finish before an error is raised."""
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [pool.submit(j) for j in jobs]
    return [f.result() for f in futures]


def pdir_of(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", name):
        sys.exit("Use a short lowercase name: letters, digits, - or _ (e.g. alex).")
    return ROOT / "people" / name


def cmd_check(_):
    ok = True
    try:
        import anthropic  # noqa: F401
        import fitz  # noqa: F401
    except ImportError as e:
        print(f"missing Python package: {e.name}. Run: pip install -r requirements.txt")
        ok = False
    has_ant = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or shutil.which("ant"))
    ok &= has_ant
    print(
        ("ok  " if has_ant else "!!  ")
        + "Claude API: "
        + (
            "ANTHROPIC_API_KEY set"
            if os.environ.get("ANTHROPIC_API_KEY")
            else "`ant` CLI found (run `ant auth login` once)"
            if shutil.which("ant")
            else "no key found. Run `ant auth login` or put ANTHROPIC_API_KEY in .env"
        )
    )
    treg = switches.treg()
    print(("ok  " if treg else "--  ") + "treg (optional, company growth): " + (treg or "not found; growth is left out"))
    print("--  LinkedIn search: " + ("ON. For your own use only: LinkedIn's terms forbid it" if switches.linkedin() else "off"))
    print("--  people to write to: " + ("ON. You are responsible for that personal data" if switches.contacts() else "off"))
    fc = bool(os.environ.get("FIRECRAWL_API_KEY"))
    print(("ok  " if fc else "--  ") + "Firecrawl (optional): " + ("key set" if fc else "no FIRECRAWL_API_KEY in .env"))
    from . import open_jobs

    print(
        ("ok  " if open_jobs.enabled() else "--  ")
        + "employers' hiring systems (free): "
        + ("on" if open_jobs.enabled() else "off. Run: pip install -r requirements.txt")
    )
    sys.path.insert(0, str(ENGINE))
    os.environ.setdefault("RADAR_PERSON", "_check")
    from browser import find_browser  # noqa: E402

    b = find_browser()
    print(("ok  " if b else "??  ") + "browser for PDFs: " + (str(b) if b else "none; CVs will be HTML only"))
    shutil.rmtree(ROOT / "people" / "_check", ignore_errors=True)
    print("\nReady." if ok else "\nFix the lines marked !! first.")


def cmd_init(a):
    from . import llm
    from .llm import LLMError
    from .steps import extract

    pdir = pdir_of(a.name)
    (pdir / "data").mkdir(parents=True, exist_ok=True)
    src = Path(a.cv).expanduser()
    if src.suffix.lower() != ".pdf" or not src.exists():
        sys.exit("--cv must be an existing PDF file.")
    if src.resolve() != (pdir / "cv.pdf").resolve():
        shutil.copy2(src, pdir / "cv.pdf")
    llm.DATA_DIR = pdir / "data"
    before = len(llm.costs.rows(llm.DATA_DIR))
    try:
        extract(pdir)
    except LLMError as e:
        sys.exit(str(e))
    finally:
        llm.costs.report(llm.DATA_DIR, before, "Reading your CV cost")
    # render the untailored CV once so it can be compared with the original
    (pdir / "data" / "top15.json").exists() or (pdir / "data" / "top15.json").write_text("[]", encoding="utf-8")
    engine("cv_render.py", a.name)
    prof = json.loads((pdir / "data" / "profile.json").read_text(encoding="utf-8"))
    print(f"""
Set up {prof.get("name")}: {prof.get("looking_for")}
Check two things before the paid scan:
  1. people/{a.name}/site/cv/base.html (or output/cv/*standard.pdf) looks like your CV. If a word is off,
     fix it in people/{a.name}/data/cv_base.json and run `python -m radar render {a.name}`.
  2. people/{a.name}/data/profile.json has the right roles, searches and cities.
Then: python -m radar run {a.name}""")


def cmd_render(a):
    pdir_of(a.name)
    engine("cv_render.py", a.name)


def cmd_run(a):
    from . import llm
    from .llm import LLMError
    from .steps import classify, contacts, pick

    pdir = pdir_of(a.name)
    if not (pdir / "data" / "profile.json").exists():
        sys.exit(f"Run `python -m radar init {a.name} --cv your_cv.pdf` first.")
    llm.DATA_DIR = pdir / "data"
    before = len(llm.costs.rows(llm.DATA_DIR))
    try:
        if not a.skip_scan:
            from . import open_jobs, web_jobs
            from .steps import name_roles

            name_roles(pdir)
            use_web = web_jobs.enabled() and not a.no_web
            prof = json.loads((pdir / "data" / "profile.json").read_text(encoding="utf-8"))

            def linkedin():
                engine("fetch_jobs.py", a.name)
                print("[done] fetch_jobs.py")

            def web():
                print("\n> employers' own job pages (Firecrawl)")
                found = web_jobs.fetch_pages(pdir)
                print("[done] own job pages (Firecrawl)")
                return found

            def hiring_systems():
                print("\n> employers' hiring systems (free)")
                found = open_jobs.fetch(prof)
                print("[done] employers' hiring systems (free)")
                return found

            use_open, use_linkedin = open_jobs.enabled(), switches.linkedin()
            if not (use_open or use_web or use_linkedin):
                sys.exit("No job source is on. Run: pip install -r requirements.txt")
            # all searches at once; the results are joined afterwards
            found = together(*([linkedin] if use_linkedin else []), *([hiring_systems] if use_open else []), *([web] if use_web else []))
            found = found[1:] if use_linkedin else found
            if not use_linkedin:
                if use_open and not found[0]["jobs"] and not use_web:  # the last search is kept
                    errors = found[0]["errors"]
                    if errors:
                        sys.exit(
                            f"The job lists couldn't be reached. Search again in a few minutes. Your last results are still here. ({'; '.join(errors)[:200]})"
                        )
                    sys.exit("No open jobs match yet. Add more roles or cities.")
                (pdir / "data" / "raw.json").write_text(
                    json.dumps(
                        {
                            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "searches": len(prof.get("locations") or []),
                            "cost_usd": 0,
                            "errors": [],
                            "jobs": [],
                        }
                    ),
                    encoding="utf-8",
                )
            if use_open:
                open_jobs.add_open_jobs(pdir, found.pop(0))
            if use_web:
                web_jobs.add_web_jobs(pdir, found.pop(0))
        engine("build.py", a.name, "--candidates")
        print("\n> classify companies (Claude)")
        classify(pdir)
        engine("build.py", a.name, "--shortlist")
        short = json.loads((pdir / "data" / "shortlist.json").read_text(encoding="utf-8"))
        cos = json.loads((ROOT / "shared" / "companies.json").read_text(encoding="utf-8"))
        pairs = sorted(
            {f"{r['company']}={cos[r['company']]['domain']}" for rows in short.values() for r in rows if (cos.get(r["company"]) or {}).get("domain")}
        )
        if pairs and switches.treg():
            engine("research_growth.py", a.name, *pairs)
            engine("build.py", a.name, "--shortlist")
        print("\n> pick the 15 and tailor (Claude)")
        pick(pdir)

        # each of these only needs the picks and writes its own file
        def cvs():
            engine("cv_render.py", a.name)
            print("[done] cv_render.py")

        def people():
            print("\n> people who joined recently (treg)")
            from .people import PeopleError, find

            try:
                find(pdir, picks=picks)
            except PeopleError as e:  # everything else is ready: finish without them, they can be looked up later
                print(f"  skipped: {e}")
            print("[done] people who joined recently")

        def hiring():
            print("\n> people to write to (Claude + web search)")
            contacts(pdir, top=top)
            print("[done] people to write to")

        from .people import picks_of

        top, picks = json.loads((pdir / "data" / "top15.json").read_text(encoding="utf-8")), picks_of(pdir)  # read before cv_render rewrites it
        with_people = switches.contacts()
        together(cvs, *([people] if with_people and not a.no_people else []), *([hiring] if with_people and a.contacts else []))
        if with_people and a.contacts:
            engine("outreach_render.py", a.name)
    except LLMError as e:
        llm.costs.report(llm.DATA_DIR, before)
        sys.exit(str(e))
    engine("build.py", a.name)
    engine("enrich_site.py", a.name)
    engine("site.py", a.name)
    llm.costs.report(llm.DATA_DIR, before)
    print(f"\nDone. See it with: python -m radar serve {a.name}\nCV PDFs: people/{a.name}/output/cv/")


MORE = 50  # roles added to the page each time


def cmd_more(a):
    """More roles from the last search: the ones already scored first, then the matches nobody has read yet. Claude isn't asked."""
    from .open_jobs import read_more

    pdir = pdir_of(a.name)
    path = pdir / "site" / "jobs.json"
    if not path.exists() or not (pdir / "data" / "raw.json").exists():
        sys.exit(f"No results yet. Run `python -m radar run {a.name}` first.")
    site = json.loads(path.read_text(encoding="utf-8"))
    if (site.get("more") or {}).get("ready", 0) < MORE:
        read_more(pdir)
    (pdir / "data" / "shown.json").write_text(json.dumps({"limit": len(site["jobs"]) + MORE}), encoding="utf-8")
    engine("build.py", a.name, "--more")
    engine("enrich_site.py", a.name)
    engine("site.py", a.name)


def cmd_add(a):
    """A job the person found: its ad comes in on standard input or from a file. Exits with 3 when the message is for them."""
    from . import llm, own_jobs

    pdir = pdir_of(a.name)
    if not (pdir / "site" / "jobs.json").exists():
        sys.exit(f"No results yet. Run `python -m radar run {a.name}` first.")
    text = Path(a.file).read_text(encoding="utf-8") if a.file else sys.stdin.buffer.read().decode("utf-8", "replace")
    llm.DATA_DIR = pdir / "data"
    try:
        jid = own_jobs.add(pdir, {"text": text, **{k: getattr(a, k) for k in own_jobs.FIELDS}})
    except (own_jobs.OwnJobError, llm.LLMError) as e:
        print(e)
        sys.exit(3)
    try:
        engine("cv_render.py", a.name, "--only", jid)
        engine("build.py", a.name, "--own")
    except SystemExit:  # half an entry is worse than none
        own_jobs.remove(pdir, jid)
        raise


def cmd_people(a):
    if not switches.contacts():
        sys.exit("Looking up people is off. RADAR_CONTACTS=1 in .env turns it on, for your own use.")
    from . import llm
    from .people import PeopleError, find

    pdir = pdir_of(a.name)
    if not (pdir / "data" / "top15.json").exists():
        sys.exit(f"No picks yet. Run `python -m radar run {a.name}` first.")
    llm.DATA_DIR = pdir / "data"
    before = len(llm.costs.rows(llm.DATA_DIR))
    try:
        find(pdir)
    except PeopleError as e:
        sys.exit(str(e))
    finally:
        llm.costs.report(llm.DATA_DIR, before)
    from .app import sync_site

    sync_site(pdir)


def cmd_app(a):
    if a.accounts:
        os.environ["RADAR_ACCOUNTS"] = "1"
    from .app import serve

    serve(a.port, not a.no_browser)


def account_link(kind, code):
    return f"{os.environ.get('RADAR_URL', 'http://localhost:8770').rstrip('/')}/{kind}?code={code}"


def cmd_invite(a):
    from . import accounts

    print("Each link makes one account, within 14 days:")
    for _ in range(max(1, min(a.count, 50))):
        print("  " + account_link("join", accounts.new_link("invite")))


def cmd_accounts(a):
    """Who has an account and what they have left this week. With --reset or --give, change one."""
    from . import accounts

    try:
        if a.reset:
            print("Send them this link. It works once, for a day:\n  " + account_link("reset", accounts.reset_link(a.reset)))
        elif a.give:
            slug, email = a.give
            if not pdir_of(slug).is_dir():
                sys.exit(f"There is no people/{slug}.")
            accounts.give(slug, accounts.id_of(email))
            print(f"people/{slug} now belongs to {email}.")
        else:
            for u in accounts.people():
                used = ", ".join(f"{v['left']} of {v['of']} {accounts.KINDS[k]} left" for k, v in u["left"].items())
                print(f"{u['email']}  {used}  [{', '.join(u['slugs'])}]")
    except accounts.AccountError as e:
        sys.exit(str(e))


def cmd_outcomes(a):
    from .outcomes import report

    report(pdir_of(a.name))


def cmd_serve(a):
    site = pdir_of(a.name) / "site"
    if not (site / "index.html").exists():
        sys.exit(f"No site yet. Run `python -m radar run {a.name}` first.")
    url = f"http://localhost:{a.port}/"
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    with http.server.ThreadingHTTPServer(("127.0.0.1", a.port), handler) as srv:
        print(f"Serving {site} at {url} (Ctrl+C to stop)")
        if not a.no_browser:
            webbrowser.open(url)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    load_env()
    ap = argparse.ArgumentParser(prog="radar", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="check keys and tools").set_defaults(f=cmd_check)
    p = sub.add_parser("app", help="open the app: upload a CV, answer a few questions, see results")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--accounts", action="store_true", help="several people use it: they sign in and see only their own results")
    p.set_defaults(f=cmd_app)
    p = sub.add_parser("invite", help="links for people to make an account")
    p.add_argument("count", nargs="?", type=int, default=1)
    p.set_defaults(f=cmd_invite)
    p = sub.add_parser("accounts", help="who has an account, and what they have left this week")
    p.add_argument("--reset", metavar="EMAIL", help="a link for them to choose a new password")
    p.add_argument("--give", nargs=2, metavar=("NAME", "EMAIL"), help="hand people/NAME, made without accounts, to this person")
    p.set_defaults(f=cmd_accounts)
    p = sub.add_parser("init", help="read a CV and set up the search")
    p.add_argument("name")
    p.add_argument("--cv", required=True)
    p.set_defaults(f=cmd_init)
    p = sub.add_parser("render", help="re-render the CVs after editing cv_base.json")
    p.add_argument("name")
    p.set_defaults(f=cmd_render)
    p = sub.add_parser("run", help="scan, research, pick, tailor and build the site")
    p.add_argument("name")
    p.add_argument("--contacts", action="store_true", help="also find people to write to and draft emails (needs RADAR_CONTACTS=1)")
    p.add_argument("--no-people", action="store_true", help="don't look up who joined each company recently")
    p.add_argument("--no-web", action="store_true", help="skip employers' own job pages even if FIRECRAWL_API_KEY is set")
    p.add_argument("--skip-scan", action="store_true", help="reuse the last job scan (data/raw.json)")
    p.set_defaults(f=cmd_run)
    p = sub.add_parser("more", help="show more roles from the last search")
    p.add_argument("name")
    p.set_defaults(f=cmd_more)
    p = sub.add_parser("add", help="score a job ad you found yourself and adapt your CV to it")
    p.add_argument("name")
    p.add_argument("file", nargs="?", help="a text file with the ad (or pipe the text in)")
    for k, what in (("title", "job title"), ("company", "employer"), ("location", "place"), ("url", "link to apply, never opened")):
        p.add_argument(f"--{k}", default="", help=what)
    p.set_defaults(f=cmd_add)
    p = sub.add_parser("people", help="find people at your picks' companies (needs RADAR_CONTACTS=1)")
    p.add_argument("name")
    p.set_defaults(f=cmd_people)
    p = sub.add_parser("serve", help="open the results page")
    p.add_argument("name")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--no-browser", action="store_true")
    p.set_defaults(f=cmd_serve)
    p = sub.add_parser("outcomes", help="how your applications went: replies, interviews, offers")
    p.add_argument("name")
    p.set_defaults(f=cmd_outcomes)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
