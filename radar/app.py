"""The radar as a local app: upload a CV, answer a few questions, watch it run, open the results.

  python -m radar app            -> http://localhost:8770

Runs only on this computer (bound to 127.0.0.1). Each person's files stay in people/<name>/.
With accounts on (radar/accounts.py), people sign in and reach only their own files; Handler.stopped() decides that for every request.
Steps run one at a time per person as `python -m radar init|run`, so the app and the command line do the same thing.
"""

import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "engine"))
import costs  # noqa: E402
import past  # noqa: E402
import places  # noqa: E402
import requirements  # noqa: E402
import roles  # noqa: E402
import switches  # noqa: E402

from radar import accounts, admin, files, open_jobs, outcomes, own_jobs  # noqa: E402

WEB = ROOT / "web"
PEOPLE = ROOT / "people"
MAX_MB = int(os.environ.get("RADAR_MAX_CV_MB") or 10)  # AWS Lambda takes less
MAX_CV = MAX_MB * 1024 * 1024
LINKEDIN = "Searching LinkedIn for roles"
CONTACTS = "Finding who is hiring for each role"
PEOPLE_STEP = "Finding people to reach out to"
VERSION = 8  # raise when web/ needs something new from this file: the page then asks for a restart
WEB_JOBS = "Searching employers' own job pages"
OPEN_JOBS = "Searching employers' hiring systems"
TOGETHER = [
    {"fetch_jobs.py", "employers' hiring systems (free)", "own job pages (Firecrawl)"},
    {"cv_render.py", "people who joined recently", "people to write to"},
]  # run at the same time
STEPS = [  # (marker printed by `radar run`, label shown in the app)
    ("fetch_jobs.py", LINKEDIN),
    ("employers' hiring systems (free)", OPEN_JOBS),
    ("own job pages (Firecrawl)", WEB_JOBS),
    ("build.py --candidates", "Scoring every post on your match matrix"),
    ("classify companies", "Checking what kind of employer each one is"),
    ("research_growth.py", "Checking which companies are growing"),
    ("pick the 15", "Picking your 15 and tailoring your CV"),
    ("cv_render.py", "Printing your tailored CVs"),
    ("people who joined recently", PEOPLE_STEP),
    ("people to write to", CONTACTS),
    ("enrich_site.py", "Placing companies on the map"),
    ("> site.py", "Building your page"),
]
JOBS = {}  # slug -> {"proc": Popen|None, "kind": "init"|"run", "lines": [...], "started": t}
LOCK = threading.Lock()


def slug_of(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "me"
    return s if s != "example" else "example-me"


def pdir(slug):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", slug or ""):
        raise ValueError("bad name")
    return PEOPLE / slug


def read_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def state_path(slug):
    return pdir(slug) / "data" / "app_state.json"


def set_state(slug, **kw):
    st = read_json(state_path(slug), {}) or {}
    st.update(kw, updated=time.time())
    state_path(slug).write_text(json.dumps(st, indent=1), encoding="utf-8")
    return st


def remote():
    """The AWS Lambda function that runs the searches, when they don't run on this server (radar/cloud.py)."""
    return os.environ.get("RADAR_WORKER", "")


def current(slug):
    """The last reading or search started for this person: {kind, lines, started, going, ok}, or None."""
    if remote():
        row = next((r for r in accounts.jobs(slug) if r["kind"] in ("run", "init")), None)
        return row and {
            "kind": row["kind"],
            "lines": row["lines"],
            "started": accounts.seconds(row["at"]),
            "going": accounts.going(row),
            "ok": row["state"] == "done",
        }
    j = JOBS.get(slug)
    if not j:
        return None
    going = bool(j["proc"] and j["proc"].poll() is None)
    return {"kind": j["kind"], "lines": j["lines"], "started": j["started"], "going": going, "ok": not going and j["proc"].returncode == 0}


def start(slug, kind, *extra):
    """Run `python -m radar <kind> <slug> ...` in the background and keep its output."""
    stage = {"stage": "reading" if kind == "init" else "running", "error": None, "failed": None, "limit": None}
    if remote():
        if running(slug):
            return False
        hand_over(slug, kind, [kind, slug, *extra], stage)
        return True
    with LOCK:
        j = JOBS.get(slug)
        if j and j["proc"] and j["proc"].poll() is None:
            return False
        launch(slug, kind, [kind, slug, *extra], accounts.begin(slug, kind) if switches.accounts() else None)
        set_state(slug, **stage)
    threading.Thread(target=_pump, args=(slug,), daemon=True).start()
    return True


def hand_over(slug, kind, args, stage=None, **more):
    """Have the other Lambda function do it. What it needs is in the bucket before it is asked."""
    import boto3

    use = accounts.begin(slug, kind)
    try:
        if stage:
            set_state(slug, **stage)
        files.save(PEOPLE, slug)
        job = {"use": use, "slug": slug, "kind": kind, "args": args, **more}
        boto3.client("lambda").invoke(FunctionName=remote(), InvocationType="Event", Payload=json.dumps(job).encode())
    except BaseException:
        accounts.end(use, False, error="It could not be started.")
        raise
    return use


def launch(slug, kind, args, use):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "radar", *args],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    before = len(costs.rows(pdir(slug) / "data"))
    JOBS[slug] = {"proc": proc, "kind": kind, "lines": [], "started": time.time(), "use": use, "before": before}


def steps_in(lines):
    """Only the lines progress() reads: which steps started and finished. The rest stays in the person's own log."""
    return [line[:200] for line in lines if any(m in line for m, _ in STEPS) or any(re.search(rx, line) for rx, _ in FOUND)][-60:]


def keep_telling(j):
    """While a step runs, say in the database that it is alive and how far it is."""
    said, when = None, 0.0
    while j["proc"].poll() is None:
        now = steps_in(j["lines"])
        if now != said or time.time() - when > 20:
            try:
                accounts.beat(j["use"], now)
                said, when = now, time.time()
            except Exception as e:  # the search itself goes on
                print(f"  couldn't note the progress: {type(e).__name__}", file=sys.stderr)
        time.sleep(2)


def _pump(slug):
    """Follow what launch() started to its end, save everything, and start what comes next."""
    j, then, error = JOBS[slug], None, None
    if j["use"]:
        threading.Thread(target=keep_telling, args=(j,), daemon=True).start()
    try:
        code = _follow(slug, j)
        for left in (2, 1, 0):  # they may have answered the questions meanwhile, in another copy of the app
            files.fetch(PEOPLE, slug)
            then, error = _finish(slug, j["kind"], code, j["lines"])
            try:
                files.save(PEOPLE, slug)
                break
            except files.Changed:
                if not left:
                    raise
    except Exception:
        traceback.print_exc()
        then, error = None, "Its results couldn't be saved."
    if j["use"]:
        paid = costs.rows(pdir(slug) / "data")[j["before"] :]
        done = steps_in(j["lines"])
        accounts.end(j["use"], error is None, done, error, sum(r["usd"] for r in paid), sum(r.get("credits") or 0 for r in paid))
    if then is not None:
        try:
            start(slug, "run", *then)
        except accounts.AccountError as e:
            set_state(slug, stage="error", error=str(e), failed="run", limit=True)
            files.save(PEOPLE, slug)


def _follow(slug, j):
    log = pdir(slug) / "data" / "app_log.txt"
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"\n=== {j['kind']} {time.strftime('%Y-%m-%d %H:%M')} ===\n")
        for line in j["proc"].stdout:
            j["lines"].append(line.rstrip())
            f.write(line)
            f.flush()
    return j["proc"].wait()


def _finish(slug, kind, code, lines):
    """Write down how it ended. Returns (how to start the search that comes next, or None; what went wrong, or None)."""
    st = read_json(state_path(slug), {}) or {}
    if code:
        msg = next((l for l in reversed(lines) if l.strip()), f"stopped (exit {code})")
        if kind == "init" and st.get("renewing"):  # the new CV couldn't be read: put the earlier one back
            restore_cv(pdir(slug), st["renewing"])
            set_state(
                slug,
                stage="done" if (pdir(slug) / "site" / "index.html").exists() else "questions",
                read=True,
                renewing=None,
                notice="Your new CV couldn't be read, so your earlier CV is still in use. "
                + ("Export it as a PDF again and try once more." if re.match(r"[\w.]+(Error|Exception)\b", msg) else msg[-200:]),
            )
        else:
            set_state(slug, stage="error", error=msg[-400:], failed=kind)
        odd = re.match(r"([\w.]+(?:Error|Exception))\b", msg)  # its text may quote their CV, and the admin page shows this
        return None, f"{odd[1]} (the details are in this person's app_log.txt)" if odd else msg[-300:]
    if kind != "init":
        set_state(slug, stage="done", finished=time.time())
        return None, None
    d, then = pdir(slug), st.get("then")
    if st.get("renewing") and read_json(d / "data" / "top15.json"):
        print_cvs(slug)  # the results already on the page now use the new CV; changes made to the old one no longer apply
        sync_site(d)
    st = set_state(slug, stage="questions", read=True, renewing=None, then=None)
    if not st.get("answered"):
        return None, None
    a = read_json(d / "data" / "answers.json", {}) or {}
    from radar.steps import apply_answers

    apply_answers(d, a)
    return [*run_flags(a), *(["--skip-scan"] if then == "same" and (d / "data" / "raw.json").exists() else [])], None


def work(job):
    """What hand_over() asked for, from start to end, on the server made for it."""
    if not accounts.claim(job["use"]):
        return
    slug = job["slug"]
    files.fetch(PEOPLE, slug, "*")
    if job["kind"] in ("run", "init"):
        launch(slug, job["kind"], job["args"], job["use"])
        return _pump(slug)
    try:
        step_and_note(slug, job["use"], job["args"], job.get("text"), job["failed"])
    except ValueError:
        pass  # noted in the database, where the page is waiting for it


def run_flags(a):
    return (["--contacts"] if a.get("contacts") else []) + (["--no-web"] if a.get("web") is False else [])


TRACK_FIELDS = {
    "saved",
    "status",
    "hist",
    "cv",
    "pick",
    "followed",
    "note",
    "next",
    "title",
    "company",
    "location",
    "url",
    "region",
    "category",
    "ctype",
    "score",
    "posted",
    "updated",
    "fit",
}
TRACK_LOCK = threading.Lock()


def merge_tracker(d, recs):
    """Save the results page's tracker to data/tracker.json, keeping the newer copy of each role. It outlives runs,
    so outcomes add up across weeks. Returns the merged tracker."""
    if not isinstance(recs, dict) or len(recs) > 5000:
        raise ValueError("expected an object of roles")
    with TRACK_LOCK:
        path = d / "data" / "tracker.json"
        cur = read_json(path, {}) or {}
        for jid, r in recs.items():
            if not (isinstance(jid, str) and len(jid) <= 80 and isinstance(r, dict)):
                raise ValueError("bad role record")
            r = {k: v for k, v in r.items() if k in TRACK_FIELDS}
            if str(r.get("updated", "")) >= str((cur.get(jid) or {}).get("updated", "")):
                cur[jid] = r
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return cur


MORE = set()  # people whose list is being extended right now


def running(slug):
    if remote():
        return any(accounts.going(r) for r in accounts.jobs(slug))
    j = JOBS.get(slug)
    return slug in MORE or bool(j and j["proc"] and j["proc"].poll() is None)


SITE_LOCK = threading.Lock()


REQS = 5  # raise when engine/requirements.py reads ads differently: saved results are then checked again when the app starts


def check_requirements(d, site):
    """Compare every job on the page with the CV as it is now. Results without the scan's ad texts keep what they had."""
    raw, own = read_json(d / "data" / "raw.json"), read_json(d / "data" / "own.json", []) or []
    facts = requirements.cv_facts(read_json(d / "data" / "cv_base.json", {}) or {}, read_json(d / "data" / "profile.json", {}) or {}) if raw or own else {}
    if own:
        requirements.attach(site.get("own", []), [o["job"] for o in own], facts)
    if raw:
        requirements.attach(site.get("jobs", []), raw.get("jobs", []), facts)
        requirements.doors(site, raw.get("jobs", []), facts)
        site["reqs"] = REQS


def place_again(d, site):
    """Results made before places came from open data: work every pin out again. Nothing goes online."""
    raw = {requirements.job_key(j): j for j in (read_json(d / "data" / "raw.json") or {}).get("jobs", [])}
    known = read_json(ROOT / "shared" / "addresses.json", {}) or {}
    for j in site.get("jobs", []):
        r = raw.get(str(j.get("id"))) or {}
        j["geo"] = places.locate(j.get("location"), r.get("country"), r.get("office"), known)
    site["geo_v"] = places.VERSION


def update_old_results():
    """Results made before this version get the requirements check too, without a new search."""
    for d in PEOPLE.iterdir():
        update_old_result(d)


def update_old_result(d):
    path = d / "site" / "jobs.json"
    try:
        with SITE_LOCK:
            site = read_json(path)
            if site and site.get("reqs") != REQS:
                check_requirements(d, site)
                save_site(path, site)
        for one in (path, *(d / "past").glob("*/jobs.json")):
            with SITE_LOCK:
                site = read_json(one)
                if site and site.get("geo_v") != places.VERSION:
                    place_again(d, site)
                    save_site(one, site)
    except Exception:  # one person's odd file must not stop the app from starting
        traceback.print_exc()


def save_site(path, site):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(site, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def sync_site(d):
    """Put the current picks, CVs and people into the results page's data, without running anything else."""
    path = d / "site" / "jobs.json"
    with SITE_LOCK:
        site = read_json(path)
        if not site:
            return
        site["top15"] = read_json(d / "data" / "top15.json", site.get("top15", []))
        own = {o["job"]["job_id"]: o["pick"] for o in read_json(d / "data" / "own.json", []) or []}
        site["own"] = [{**j, "pick": own[j["id"]]} for j in site.get("own", []) if j["id"] in own]
        site["contacts"] = switches.contacts()
        site["people"] = people_for(d, site["top15"]) if switches.contacts() else {}
        check_requirements(d, site)
        save_site(path, site)


def people_for(d, top):
    known = read_json(d / "data" / "people.json", {}) or {}
    return {t["id"]: known[t["id"]] for t in top if t["id"] in known}


CV_LOCK = threading.Lock()


def print_cvs(slug, *args):
    """Print the CVs again from what is saved. Claude isn't asked. False when it failed (the reason goes to the app's window)."""
    p = subprocess.run(
        [sys.executable, str(ROOT / "engine" / "cv_render.py"), "--person", slug, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    if p.returncode:
        print(p.stderr[-2000:], file=sys.stderr)
    return not p.returncode


def set_cv(slug, job_id, off):
    """Undo changes to one pick's CV or put them back, and print that CV again. `off`: ids of the changes to leave out,
    or None to print it again as it is and fill in any reason that is missing. Returns the updated pick."""
    d = pdir(slug)
    with CV_LOCK:
        path = d / "data" / "top15.json"
        top = read_json(path, []) or []
        t = next((t for t in top if t["id"] == job_id), None)
        if not t:  # a job they added themselves
            path = own_jobs.path(d)
            top = read_json(path, []) or []
            t = next((o["pick"] for o in top if o["pick"]["id"] == job_id), None)
        if not t or not t.get("tailoring"):
            raise ValueError("That CV has no changes to undo.")
        if off is not None:
            tail = t["tailoring"]
            known = {*(tail.get("pdf_edits") or {}), *(tail.get("pdf_orders") or {})}
            if not isinstance(off, list) or not all(isinstance(i, str) and i in known for i in off):
                raise ValueError("Unknown change. Reload the page and try again.")
            t["off"] = sorted(set(off))
        elif any(not (t["tailoring"].get("pdf_why") or {}).get(i) for i in t["tailoring"].get("pdf_edits") or {}):
            from radar import llm, steps

            llm.DATA_DIR = d / "data"
            site = read_json(d / "site" / "jobs.json", {}) or {}
            job = next((j for j in [*site.get("jobs", []), *site.get("own", [])] if j.get("id") == job_id), {})
            try:
                steps.explain_changes(d, t, job.get("desc") or "")
            except llm.LLMError as e:  # the CV and its changes still show, just without the missing reasons
                print(f"  no reasons written: {e}", file=sys.stderr)
        before = path.read_bytes()
        path.write_text(json.dumps(top, ensure_ascii=False, indent=1), encoding="utf-8")
        if not print_cvs(slug, "--only", job_id):
            path.write_bytes(before)  # what is saved must match the CV on disk
            raise ValueError("Couldn't print the CV again. Close it if it's open in another program, then try again.")
        sync_site(d)
        return next(t for t in (o.get("pick", o) for o in read_json(path)) if t["id"] == job_id)


CV_FILES = ("cv.pdf", "data/cv_base.json", "data/profile.json")


def renew_cv(slug, body, then):
    """Swap in a new CV. Name, answers, saved roles and applications stay. The earlier CV is kept in data/cv_history/."""
    d = pdir(slug)
    keep = d / "data" / "cv_history" / time.strftime("%Y-%m-%d-%H%M%S")
    keep.mkdir(parents=True, exist_ok=True)
    for f in CV_FILES:
        if (d / f).exists():
            shutil.copy2(d / f, keep / Path(f).name)
    (d / "cv.pdf").write_bytes(body)
    set_state(slug, read=False, renewing=keep.name, then=then, notice=None, answered=(d / "data" / "answers.json").exists())
    start(slug, "init", "--cv", str(d / "cv.pdf"))


def restore_cv(d, name):
    keep = d / "data" / "cv_history" / name
    for f in CV_FILES:
        if (keep / Path(f).name).exists():
            shutil.copy2(keep / Path(f).name, d / f)


def setup_status():
    """What is installed, as yes/no only: never the keys themselves. Found does not mean the key or login is valid."""
    from browser import find_browser

    return {
        "version": VERSION,
        "max_mb": MAX_MB,
        "packages": all(importlib.util.find_spec(m) for m in ("anthropic", "fitz", "duckdb")),
        "claude": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or shutil.which("ant")),
        "treg": bool(switches.treg()),
        "browser": bool(find_browser()),
        "firecrawl": bool(os.environ.get("FIRECRAWL_API_KEY")),
        "contacts": switches.contacts(),
        "linkedin": switches.linkedin(),
    }


# what the search has just found, in the person's words: (what `radar run` prints, what the page says)
FOUND = [
    (r"^\s+(\d+) open jobs fit the roles and places, reading the best (\d+)", "{0} open jobs fit your roles and places. Reading the best {1}."),
    (r"^\s+(\d+) pages found, reading them", "Reading {0} job pages from employers' own sites."),
    (r"^\s+(\d+) jobs added from employers' hiring systems", "{0} jobs read. Comparing them with your CV next."),
    (r"^(\d+) companies to classify", "Looking up {0} employers you haven't seen before."),
]


def detail(lines):
    for line in reversed(lines):
        for rx, say in FOUND:
            if m := re.search(rx, line):
                return say.format(*(f"{int(x):,}" for x in m.groups()))
    return ""


def progress(slug, j):
    """How far current(slug) is, as the page shows it."""
    lines = j["lines"] if j else []
    text = "\n".join(lines)
    seen = [i for i, (marker, _) in enumerate(STEPS) if marker in text]
    last = seen[-1] if seen else -1
    # steps in the same group run together: each is done when it says so, or when a later step has started
    group = lambda i: next((g for g in TOGETHER if STEPS[i][0] in g), {STEPS[i][0]})  # noqa: E731
    over = {i for i in seen if f"[done] {STEPS[i][0]}" in text or (i < last and group(i) is not group(last) and STEPS[last][0] not in group(i))}
    going = bool(j and j["going"])
    finished = bool(j and j["ok"])
    done = [l for i, (_, l) in enumerate(STEPS) if i in over or (finished and i <= last)]
    a = read_json(pdir(slug) / "data" / "answers.json", {}) or {}
    skip = set() if a.get("contacts") and switches.contacts() else {CONTACTS}
    if not switches.contacts():
        skip.add(PEOPLE_STEP)
    if not switches.linkedin():
        skip.add(LINKEDIN)
    if not os.environ.get("FIRECRAWL_API_KEY") or a.get("web") is False or a.get("reuse_scan"):
        skip.add(WEB_JOBS)
    if a.get("reuse_scan") or not open_jobs.enabled():
        skip.add(OPEN_JOBS)
    steps = [l for _, l in STEPS if l not in skip]
    done = [l for l in done if l in steps]
    now = [] if finished else [STEPS[i][1] for i in seen if i not in over and STEPS[i][1] in steps]
    if j and going and j["kind"] == "run" and not now:  # between two steps, or before the first: it is getting the next one ready
        now = [l for l in steps if l not in done][:1]
    return {
        "done": done,
        "current": now[-1] if now else None,
        "now": now,
        "steps": steps,
        "seconds": round(time.time() - j["started"]) if j else 0,
        "detail": detail(lines) if going else "",
        "running": going,
    }


def one_step(slug, *args, text=None, failed):
    """Run `python -m radar ...` for this person. Nothing else may change their results meanwhile. On this server it waits for the
    end and returns None. When the other Lambda function does it, returns the number to ask /api/wait about."""
    if remote():
        return hand_over(slug, args[0], list(args), text=text, failed=failed)
    with LOCK:
        if running(slug):
            raise ValueError("Something else is running. Try again when it finishes.")
        MORE.add(slug)
    try:
        step_and_note(slug, accounts.begin(slug, args[0]) if switches.accounts() else None, args, text, failed)
    finally:
        MORE.discard(slug)


def step_and_note(slug, use, args, text, failed):
    before, error = len(costs.rows(pdir(slug) / "data")), failed
    try:
        step(args, text, failed)
        files.save(PEOPLE, slug)
        error = None
    except ValueError as e:
        error = str(e)
        raise
    finally:
        if use:
            paid = costs.rows(pdir(slug) / "data")[before:]
            accounts.end(use, error is None, (), error, sum(r["usd"] for r in paid), sum(r.get("credits") or 0 for r in paid))


def step(args, text, failed):
    """Raises ValueError with a message for the person: the step's own when it exits with 3, else `failed`."""
    try:
        p = subprocess.run(
            [sys.executable, "-m", "radar", *args],
            cwd=ROOT,
            input=text or "",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
    except subprocess.TimeoutExpired:
        raise ValueError("That took too long. Try again in a minute.") from None
    if p.returncode == 3:
        raise ValueError(p.stdout.strip().splitlines()[-1])
    if p.returncode:
        print(p.stdout[-1500:], p.stderr[-1500:], file=sys.stderr)
        raise ValueError(failed)


def show_more(slug):
    """Add the next roles of the last search to the results page."""
    return one_step(slug, "more", slug, failed="Couldn't load more roles. Try again in a minute.")


def own_job(slug, a):
    """Add a job from the ad's text, or take one off the list. Returns what the page is told: their own jobs, or what to wait for."""
    d = pdir(slug)
    if "remove" in a:
        if running(slug):
            raise ValueError("Something else is running. Try again when it finishes.")
        with CV_LOCK, SITE_LOCK:
            own_jobs.remove(d, str(a["remove"]))
            site = read_json(d / "site" / "jobs.json", {}) or {}
            site["own"] = [j for j in site.get("own", []) if j["id"] != a["remove"]]
            save_site(d / "site" / "jobs.json", site)
    else:
        a = own_jobs.clean(a)  # what can be put right is said at once, before anything is spent
        fields = [f"--{k}={a[k]}" for k in own_jobs.FIELDS if a[k]]
        use = one_step(slug, "add", slug, *fields, text=a["text"], failed="Couldn't add this job. Try again in a minute.")
        if use:
            return {"wait": use}
    return {"own": (read_json(d / "site" / "jobs.json", {}) or {}).get("own", [])}


def waited(slug, use):
    """How something handed over is going: (answer, status). 202 while there is nothing to tell yet."""
    row = next((r for r in accounts.jobs(slug) if str(r["id"]) == use), None)
    if not row:
        return {"error": "not found"}, 404
    if accounts.going(row):
        return {"wait": row["id"]}, 202
    if row["state"] != "done":
        return {"error": row["error"] if row["state"] == "failed" and row["error"] else "That took too long. Try again in a minute."}, 400
    return {"ok": True, "own": (read_json(pdir(slug) / "site" / "jobs.json", {}) or {}).get("own", [])}, 200


def for_plan(site):
    """What the results page may see. On the free plan the other roles are left out here, on the server: only their number is sent."""
    site.pop("pool", None)
    if not switches.free_plan():
        return site
    first = {str(t["id"]) for t in site.get("top15", [])[: switches.FREE_JOBS]}
    rest = [j for j in site.get("jobs", []) if str(j["id"]) not in first]
    fill = {str(j["id"]) for j in rest[: switches.FREE_JOBS - len(first)]}
    site["jobs"] = [j for j in site["jobs"] if str(j["id"]) in first | fill]
    site["top15"] = site.get("top15", [])[: switches.FREE_JOBS]
    names = {j["company"] for j in site["jobs"]}
    site["growth"] = {k: v for k, v in (site.get("growth") or {}).items() if k in names}
    site["outreach"] = [o for o in site.get("outreach") or [] if o.get("company") in names]
    for d in site.get("doors") or []:
        d["jobs"] = [i for i in d["jobs"] if str(i) in first | fill]
    site["locked"] = len(rest) - len(fill) + max(0, (site.pop("more", None) or {}).get("ready", 0))
    return site


SERVED = {".html", ".css", ".js", ".json", ".pdf", ".png", ".jpg", ".svg", ".txt"}


def suggested_places(P):
    """The places read from the CV, written the way the search box writes them."""
    out = []
    for l in P.get("locations_suggested", P.get("locations", [])):
        code = (l.get("country") or places.country_of(l["linkedin"])).upper()
        if l["bucket"] != "remote" and code in places.COUNTRY_NAME:
            whole = places.norm(l["label"]) in places.NAMES
            out.append({"label": l["label"], "full": places.COUNTRY_NAME[code] if whole else f"{l['label']}, {places.COUNTRY_NAME[code]}"})
    return out


# messages meant for whoever runs the app, not for the people using it
INSIDE = re.compile(r"API|ant auth|\.env|\.py\b|\.json|treg|Firecrawl|Error\b|Exception|Traceback|exit \d|[A-Za-z]:[\\/]|/home/|radar run|billing|credit", re.I)


def stopped_early(slug, j):
    """A search on another server that ended without a word, such as one cut off by AWS's time limit. Say so, so they can try again."""
    st = read_json(state_path(slug), {}) or {}
    if j and not j["going"] and not j["ok"] and st.get("stage") in ("reading", "running"):
        j = current(slug)  # asked again: they may just have started another one
        if j and not j["going"] and not j["ok"]:
            set_state(slug, stage="error", failed=j["kind"], error="It stopped before finishing. Try again: this one doesn't count.")
            try:
                files.save(PEOPLE, slug)
            except files.Changed:  # something newer is known: the page asks again in a moment
                files.fetch(PEOPLE, slug)


def person_view(slug, j=None):
    d, j = pdir(slug), j or current(slug)
    P = read_json(d / "data" / "profile.json", {}) or {}
    st = read_json(state_path(slug), {}) or {}
    if not st and (d / "site" / "index.html").exists():
        st = {"stage": "done"}
    if st.get("error") and not st.get("limit") and INSIDE.search(st["error"]):  # app_log.txt has the details
        st["ours"] = True  # so the page doesn't blame the person's CV
        if switches.accounts():
            st["error"] = "Something went wrong on our side. Try again in a few minutes."
    return {
        "slug": slug,
        "state": st,
        "cv_date": time.strftime("%Y-%m-%d", time.localtime((d / "cv.pdf").stat().st_mtime)) if (d / "cv.pdf").exists() else None,
        "progress": progress(slug, j),
        "has_site": (d / "site" / "index.html").exists(),
        "free": switches.free_plan(),
        "has_scan": (d / "data" / "raw.json").exists(),
        "profile": {
            k: P.get(k)
            for k in (
                "name",
                "first_name",
                "looking_for",
                "level",
                "years_experience",
                "languages_label",
                "role_labels",
                "role_suggestions",
                "buckets",
                "currency",
                "employer_hint",
            )
        },
        "places": suggested_places(P),
        "answers": read_json(d / "data" / "answers.json"),
    }


SLUG = r"[a-z0-9][a-z0-9_-]{0,40}"
LIGHT = re.compile(r"^/api/(tracker|seen|answers|retry|more)/")  # changes that don't need the printed CVs here
COOKIE = "radar_session"
OPEN_PAGES = {"", "/", "/intro.html", "/signin", "/join", "/forgot", "/reset"}  # what anybody may see without signing in
ACCOUNT_PAGES = {"/signin", "/join", "/forgot", "/reset", "/account"}
OPEN_API = {"/api/account", "/api/signin", "/api/signup", "/api/forgot", "/api/reset"}


class Handler(http.server.SimpleHTTPRequestHandler):
    server_version = "radar"
    user: dict = {}  # who is signed in: {id, email, name, slugs}
    job: dict | None = None
    body: bytes | None = None
    did: list = []  # what they did in this request, for the admin page

    # ---------- accounts ----------

    def session(self):
        return next((v for k, _, v in (c.strip().partition("=") for c in (self.headers.get("Cookie") or "").split(";")) if k == COOKIE), "")

    def stopped(self):
        """True when this request may not go on; the answer has been sent. With accounts on, everything needs a sign-in except the
        lists above, and anything that names a person's folder needs to be the owner's. Others get the same answer as for
        a folder that doesn't exist."""
        path = unquote(urlparse(self.path).path)
        if not switches.accounts():
            if path in ACCOUNT_PAGES:
                self.go("/start")
            return path in ACCOUNT_PAGES
        api = path.startswith("/api/")
        try:
            self.user = accounts.who(self.session()) or {}
        except accounts.Down as e:  # nobody is let in, and nobody is told they were signed out
            self.user = {}
            if api or path not in OPEN_PAGES:
                self.send_json({"error": str(e)}, 503)
                return True
        if not self.user:
            if path in OPEN_API or not api and path in OPEN_PAGES and "p" not in parse_qs(urlparse(self.path).query):
                return False
            if api:
                self.send_json({"error": "Sign in to go on."}, 401)
            else:
                self.go("/signin?next=" + quote(self.path, safe=""))
            return True
        m = re.match(rf"^/p/({SLUG})(?:/(.*)|$)", path) or re.match(rf"^/api/[a-z-]+/({SLUG})()$", path)
        if remote() and (path == "/api/people" or m and m[1] not in self.user["slugs"]):  # it may have been made in another copy of the app
            accounts.forget(self.session())
            self.user = accounts.who(self.session()) or self.user
        if m and m[1] not in self.user["slugs"]:
            if api:
                self.send_json({"error": "not found"}, 404)
            else:
                self.send_error(404)
            return True
        if m:
            try:
                if remote() and path.startswith("/api/state/"):
                    self.job = current(m[1])  # before the files, so an end is never seen without its results
                rest = m[2] or ""
                files.fetch(PEOPLE, m[1], "*" if self.command == "POST" and not LIGHT.match(path) else rest if rest.startswith("past/") else "site/" + rest)
                if remote() and path.endswith("/jobs.json"):
                    update_old_result(PEOPLE / m[1])
            except Exception:
                traceback.print_exc()
                self.send_json({"error": "Your files can't be reached right now. Try again in a few minutes."}, 503)
                return True
        return False

    def go(self, where):
        self.send_response(302)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def address(self):
        """Where the request comes from. On AWS only radar/cloud.py can reach this server, and it says so in a header of its own."""
        return self.headers.get("X-Radar-Address") if remote() else self.client_address[0]

    def signed_in(self, code):
        """Answer with the session's cookie. Scripts can't read it, and other sites can't make the browser send it with a change."""
        secure = "; Secure" if os.environ.get("RADAR_HTTPS") == "1" else ""
        age = accounts.SESSION if code else 0
        self.send_json({"ok": True}, cookie=f"{COOKIE}={code}; Path=/; HttpOnly; SameSite=Lax; Max-Age={age}{secure}")

    def account(self, action, a):
        """POST /api/signin, signup, forgot, reset, signout, password, close."""
        text = {k: v if isinstance(v, str) else "" for k, v in a.items()}.get
        if action == "signin":
            return self.signed_in(accounts.sign_in(text("email"), text("password"), self.address()))
        if action == "signup":
            return self.signed_in(accounts.sign_up(text("email"), text("name"), text("password"), text("code")))
        if action == "forgot":
            accounts.send_reset(text("email"))
            return self.send_json({"ok": True})
        if action == "reset":
            accounts.reset_password(text("code"), text("password"))
        elif action == "password":
            return self.signed_in(accounts.change_password(self.session(), self.user["id"], text("old"), text("password")))
        elif action == "close":
            accounts.delete(self.user, text("password"), erase)
        else:
            accounts.sign_out(self.session())
        return self.signed_in("")

    def log_message(self, fmt, *args):
        if "/api/" in self.path and "state" in self.path:
            return
        sys.stderr.write("  " + fmt % args + "\n")

    def translate_path(self, path):
        u = urlparse(path)
        p = unquote(u.path)
        if "\0" in p:
            return str(WEB / "__none__")
        m = re.match(rf"^/p/({SLUG})(/.*)?$", p)
        if m and switches.accounts() and not (self.user and m[1] in self.user["slugs"]):
            return str(WEB / "__none__")  # stopped() has already refused it; this is the second lock on the same door
        if m:
            base, rest = PEOPLE / m.group(1) / "site", m.group(2) or "/"
            if v := re.search(r"^(?:/past/[^/]+)?/vendor/([\w.-]+)$", rest):  # the map library, the same for everyone
                return str(WEB / "vendor" / v.group(1))
            old = re.match(rf"^/past/({past.ID})(/.*)$", rest)
            if old and not old.group(2).startswith("/geo/"):  # an earlier search; map outlines are the same for all
                base, rest = PEOPLE / m.group(1) / "past" / old.group(1), old.group(2)
                if rest in ("/", "/index.html"):
                    return str(WEB / ("index.html" if (base / "jobs.json").is_file() else "__none__"))
            elif old:
                rest = old.group(2)
        else:
            # "/" is the intro; "/start" (and older "/?p=name" links) is the app itself
            if p in ACCOUNT_PAGES:
                return str(WEB / "account.html")
            if p == "/admin":  # for anybody else it doesn't exist
                return str(WEB / ("admin.html" if switches.accounts() and accounts.is_admin(self.user) else "__none__"))
            home = "/app.html" if "p" in parse_qs(u.query) else "/intro.html"
            base, rest = WEB, {"/": home, "": home, "/start": "/app.html"}.get(p, p)
            if rest.lstrip("/") not in ("app.html", "intro.html"):
                return str(WEB / "__none__")
        target = (base / rest.lstrip("/")).resolve()
        if base.resolve() not in target.parents and target != base.resolve():
            return str(WEB / "__none__")
        if target.is_dir():
            target = target / "index.html"
        if m and target == (base / "index.html").resolve() and target.exists():
            # the results page itself always comes from web/, so earlier results get page updates without a rerun
            return str(WEB / "index.html")
        return str(target)

    def send_json(self, obj, code=200, cookie=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def is_json(self, n):
        """JSON only: a browser can't send that cross-site without asking first, so other sites can't write here or spend money."""
        return (self.headers.get("Content-Type") or "").startswith("application/json") and n <= 2_000_000

    def end_headers(self):
        path = self.path.split("?")[0]
        if path.startswith("/p/") and (path.endswith(("jobs.json", ".html", "/")) or switches.accounts() and not re.search(r"/(vendor|geo)/", path)):
            self.send_header("Cache-Control", "no-store")  # with accounts, a CV must not stay in a shared browser after signing out
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        super().end_headers()

    def send_page(self):
        """A file of the app or of someone's results. The results' data goes through for_plan() first."""
        target = Path(self.translate_path(self.path))
        if target.suffix.lower() not in SERVED:  # also refuses Windows' other spellings of a file name, such as "jobs.json."
            return self.send_error(404)
        if target.name.lower() == "jobs.json":
            site = read_json(target)
            return self.send_json(for_plan(site)) if site else self.send_error(404)
        return super().do_GET()

    def do_HEAD(self):
        self.send_error(405)

    def do_GET(self):
        if self.stopped():
            return
        u = urlparse(self.path)
        if u.path == "/p" or re.fullmatch(rf"/p/[^/]+(/past/{past.ID})?", u.path):
            self.send_response(301)
            self.send_header("Location", u.path.rstrip("/") + "/")
            self.end_headers()
            return
        if not u.path.startswith("/api/"):
            return self.send_page()
        try:
            if u.path == "/api/account":
                me = (
                    None
                    if not self.user
                    else {"email": self.user["email"], "name": self.user["name"], "left": accounts.left(self.user["id"]), "admin": accounts.is_admin(self.user)}
                )
                return self.send_json({"accounts": switches.accounts(), "user": me})
            if u.path == "/api/setup":
                return self.send_json(setup_status())
            if u.path == "/api/suggest":
                q = parse_qs(u.query)
                text = (q.get("q") or [""])[0][:60]
                found = roles.search(text) if (q.get("kind") or [""])[0] == "roles" else [p["label"] for p in places.search(text)]
                return self.send_json({"found": found, "classic": [c[0] for c in roles.CLASSIC]})
            if u.path == "/api/people":
                out = []
                mine = self.user["slugs"] if switches.accounts() else None
                for d in [PEOPLE / s for s in mine] if mine is not None else sorted(PEOPLE.iterdir()) if PEOPLE.exists() else []:
                    if not d.is_dir() or d.name in ("example", "_check") or not (d / "cv.pdf").exists():
                        continue
                    P = read_json(d / "data" / "profile.json", {}) or {}
                    st = read_json(d / "data" / "app_state.json", {}) or {}
                    out.append(
                        {
                            "slug": d.name,
                            "name": P.get("name") or (d.name if mine is None else "Your CV"),
                            "has_site": (d / "site" / "index.html").exists(),
                            "stage": st.get("stage") or ("done" if (d / "site" / "index.html").exists() else ""),
                        }
                    )
                return self.send_json({"people": out})
            m = re.fullmatch(r"/api/tracker/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m and pdir(m.group(1)).exists():
                return self.send_json({"tracker": read_json(pdir(m.group(1)) / "data" / "tracker.json", {}) or {}})
            m = re.fullmatch(r"/api/past/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m and pdir(m.group(1)).exists():
                return self.send_json({"past": past.searches(pdir(m.group(1))), "latest": past.latest(pdir(m.group(1)))})
            m = re.fullmatch(r"/api/state/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m and pdir(m.group(1)).exists():
                if self.job:
                    stopped_early(m.group(1), self.job)
                return self.send_json(person_view(m.group(1), self.job))
            m = re.fullmatch(r"/api/wait/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m and remote():
                return self.send_json(*waited(m[1], (parse_qs(u.query).get("id") or [""])[0]))
            if u.path == "/api/admin" and accounts.is_admin(self.user):
                return self.send_json(admin.overview())
            return self.send_json({"error": "not found"}, 404)
        except ValueError as e:
            return self.send_json({"error": str(e)}, 503 if isinstance(e, accounts.Down) else 400)

    def do_POST(self):
        """Do it, save it, and only then answer: on AWS this copy may stop the moment the answer is out, and the next request may
        reach another one."""
        m = re.fullmatch(rf"/api/[a-z-]+/({SLUG})", urlparse(self.path).path)
        if not (m and files.bucket()):
            self.post()
            return self.tell()
        out, self.wfile = self.wfile, io.BytesIO()
        for left in (2, 1, 0):
            self.did = []
            try:
                self.post()
                if self.user and m[1] in self.user["slugs"] and (remote() or not running(m[1])):  # a search here saves when it ends
                    files.save(PEOPLE, m[1])
                break
            except files.Changed:  # another copy of the app changed the same file: do it again on top of that
                self.wfile = io.BytesIO()
                self._headers_buffer = []
                if not left:
                    self.did = []
                    self.send_json({"error": "Something else changed at the same time. Reload the page and try again."}, 409)
            except Exception:
                traceback.print_exc()
                self.wfile, self._headers_buffer, self.did = io.BytesIO(), [], []
                self.send_json({"error": "Your change couldn't be saved. Try again in a few minutes."}, 503)
                break
        answer, self.wfile = self.wfile.getvalue(), out
        self.tell()
        self.wfile.write(answer)

    def tell(self):
        """Note what they did for the admin page. It never gets in their way."""
        try:
            if self.did and self.user:
                accounts.events(self.user["id"], self.did)
        except Exception as e:
            print(f"  couldn't note an event: {type(e).__name__}", file=sys.stderr)

    def post(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        n = int(self.headers.get("Content-Length") or 0) if (self.headers.get("Content-Length") or "0").isdigit() else MAX_CV + 1
        if n > MAX_CV:
            return self.send_json({"error": f"The file is over {MAX_MB} MB."}, 413)
        if self.body is None:
            self.body = self.rfile.read(n)
        body = self.body
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):  # another website asking in this person's name
            return self.send_json({"error": "This can only be done from Job radar itself."}, 403)
        if self.stopped():
            return
        try:
            m = re.fullmatch(r"/api/(signin|signup|forgot|reset|signout|password|close)", u.path)
            if m and switches.accounts():
                a = json.loads(body or b"{}") if self.is_json(n) else None
                if not isinstance(a, dict):
                    return self.send_json({"error": "expected JSON"}, 400)
                return self.account(m[1], a)
            if u.path == "/api/admin" and switches.accounts():
                if not accounts.is_admin(self.user):
                    return self.send_json({"error": "not found"}, 404)
                a = json.loads(body or b"{}") if self.is_json(n) else None
                if not isinstance(a, dict):
                    return self.send_json({"error": "expected JSON"}, 400)
                return self.send_json(admin.act(a))
            if u.path == "/api/upload":
                if not body.startswith(b"%PDF"):
                    return self.send_json({"error": "That isn't a PDF. Export your CV as PDF and try again."}, 400)
                name = (q.get("name") or ["me"])[0]
                if switches.accounts():
                    accounts.may(self.user["id"], "init")  # said before anything is saved
                slug = accounts.new_slug(self.user["id"], name) if switches.accounts() else slug_of(name)
                d = pdir(slug)
                if running(slug):
                    return self.send_json({"error": f"{slug} is already running."}, 409)
                (d / "data").mkdir(parents=True, exist_ok=True)
                (d / "cv.pdf").write_bytes(body)
                state_path(slug).write_text("{}", encoding="utf-8")
                start(slug, "init", "--cv", str(d / "cv.pdf"))
                return self.send_json({"slug": slug})
            m = re.fullmatch(r"/api/tracker/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m:
                d = pdir(m.group(1))
                if not (d / "data").is_dir():
                    return self.send_json({"error": "not found"}, 404)
                if not self.is_json(n):
                    return self.send_json({"error": "expected JSON under 2 MB"}, 400)
                a, had = json.loads(body or b"{}"), read_json(d / "data" / "tracker.json", {}) or {}
                now = merge_tracker(d, a)
                self.did = outcomes.news(had, now) if switches.accounts() else []
                return self.send_json({"tracker": now})
            m = re.fullmatch(r"/api/seen/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m and switches.accounts():
                a = json.loads(body or b"{}") if self.is_json(n) else None
                if isinstance(a, dict) and a.get("kind") in ("open", "cv"):
                    self.did = [a["kind"]]
                return self.send_json({"ok": True})
            m = re.fullmatch(r"/api/renew/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m:
                slug = m.group(1)
                if slug == "example" or not (pdir(slug) / "cv.pdf").exists():
                    return self.send_json({"error": "not found"}, 404)
                if not (self.headers.get("Content-Type") or "").startswith("application/pdf") or not body.startswith(b"%PDF"):
                    return self.send_json({"error": "That isn't a PDF. Export your CV as PDF and try again."}, 400)
                if running(slug):
                    return self.send_json({"error": "A search is running. Update your CV when it finishes."}, 409)
                if switches.accounts():
                    accounts.may(self.user["id"], "init", *(["run"] if (pdir(slug) / "data" / "answers.json").exists() else []))
                renew_cv(slug, body, "same" if (q.get("then") or [""])[0] == "same" else "new")
                return self.send_json(person_view(slug))
            m = re.fullmatch(r"/api/(cv|people|email)/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m:
                action, slug = m.groups()
                if slug == "example" or not (pdir(slug) / "data" / "top15.json").exists():
                    return self.send_json({"error": "These results aren't here any more."}, 404)
                if not self.is_json(n):
                    return self.send_json({"error": "expected JSON"}, 400)
                if running(slug):
                    return self.send_json({"error": "A search is running. Try again when it finishes."}, 409)
                a = json.loads(body or b"{}")
                if not isinstance(a, dict) or not isinstance(a.get("id"), str):
                    return self.send_json({"error": "expected a role id"}, 400)
                if action != "cv" and not switches.contacts():
                    return self.send_json({"error": "Looking up people is turned off in this app."}, 403)
                if action == "cv":
                    return self.send_json({"pick": set_cv(slug, a["id"], a.get("off"))})
                return self.find_people(action, slug, a)
            m = re.fullmatch(r"/api/more/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m:
                if m[1] == "example" or not (pdir(m[1]) / "site" / "jobs.json").exists():
                    return self.send_json({"error": "These results aren't here any more."}, 404)
                if not self.is_json(n):
                    return self.send_json({"error": "expected JSON"}, 400)
                if switches.free_plan():
                    return self.send_json({"error": "More roles are part of the full plan."}, 403)
                use = show_more(m[1])
                return self.send_json({"wait": use}, 202) if use else self.send_json({"ok": True})
            m = re.fullmatch(r"/api/own/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m:
                if m[1] == "example" or not (pdir(m[1]) / "site" / "jobs.json").exists():
                    return self.send_json({"error": "These results aren't here any more."}, 404)
                if not self.is_json(n):
                    return self.send_json({"error": "expected JSON"}, 400)
                a = json.loads(body or b"{}")
                if not isinstance(a, dict):
                    return self.send_json({"error": "expected a job"}, 400)
                got = own_job(m[1], a)
                return self.send_json(got, 202 if "wait" in got else 200)
            m = re.fullmatch(r"/api/(answers|rerun|retry)/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if not m or not pdir(m.group(2)).exists():
                return self.send_json({"error": "not found"}, 404)
            action, slug = m.groups()
            d = pdir(slug)
            if slug in MORE:
                return self.send_json({"error": "Your list is being added to. Try again in a minute."}, 409)
            if action == "answers":
                a = json.loads(body or b"{}")
                if not isinstance(a, dict):
                    raise ValueError("expected answers")
                if not [r for r in a.get("roles") or [] if str(r).strip()]:
                    raise ValueError("Choose at least one role.")  # never searched for on their behalf
                if switches.accounts():
                    accounts.may(self.user["id"], "run")
                (d / "data" / "answers.json").write_text(json.dumps(a, ensure_ascii=False, indent=1), encoding="utf-8")
                j = current(slug)
                reading = bool(j and j["going"] and j["kind"] == "init")
                st = set_state(slug, answered=True, **({} if reading else {"read": (d / "data" / "profile.json").exists()}))
                if st.get("read") and (d / "data" / "profile.json").exists():
                    from radar.steps import apply_answers

                    apply_answers(d, a)
                    extra = ["--skip-scan"] if a.get("reuse_scan") and (d / "data" / "raw.json").exists() else []
                    start(slug, "run", *extra, *run_flags(a))
                return self.send_json(person_view(slug))
            if action == "retry":
                st = read_json(state_path(slug), {}) or {}
                if st.get("failed") == "init" or not (d / "data" / "profile.json").exists():
                    start(slug, "init", "--cv", str(d / "cv.pdf"))
                else:
                    a = read_json(d / "data" / "answers.json", {}) or {}
                    start(slug, "run", *run_flags(a), *(["--skip-scan"] if (d / "data" / "raw.json").exists() and q.get("skip") else []))
                return self.send_json(person_view(slug))
            return self.send_json({"error": "unknown"}, 400)
        except files.Changed:
            raise
        except (ValueError, json.JSONDecodeError) as e:
            return self.send_json({"error": str(e)}, 503 if isinstance(e, accounts.Down) else 400)
        except Exception:  # the page must always get an answer; the details go to the app's window
            traceback.print_exc()
            return self.send_json({"error": "Something went wrong. Try again in a moment."}, 500)

    def find_people(self, action, slug, a):
        from radar import llm, people

        d = pdir(slug)
        llm.DATA_DIR = d / "data"
        try:
            with PEOPLE_LOCK:
                if action == "email":
                    people.find_email(d, a["id"], str(a.get("person") or ""), paid=a.get("paid") is True)
                else:
                    had = read_json(d / "data" / "people.json", {}) or {}
                    ids = (
                        [t["id"] for t in read_json(d / "data" / "top15.json", []) if not (had.get(t["id"]) or {}).get("people")]
                        if a["id"] == "all"
                        else [a["id"]]
                    )
                    if ids:
                        people.find(d, ids)
        except people.PeopleError as e:
            return self.send_json({"error": str(e)}, 502)
        sync_site(d)
        if a["id"] == "all":
            return self.send_json({"people": people_for(d, read_json(d / "data" / "top15.json", []))})
        return self.send_json({"entry": people_for(d, [{"id": a["id"]}]).get(a["id"])})


def erase(slugs):
    """Delete everything of these people: CV, answers, results and applications. For someone closing their account."""
    if any(running(s) for s in slugs):
        raise accounts.AccountError("A search is running. Close your account when it finishes.")
    for s in slugs:
        files.erase(s)
        if pdir(s).exists():
            shutil.rmtree(pdir(s))
        JOBS.pop(s, None)


PEOPLE_LOCK = threading.Lock()  # one paid lookup at a time, so a double click can't pay twice


def serve(port=8770, open_browser=True):
    PEOPLE.mkdir(exist_ok=True)
    update_old_results()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://localhost:{port}/"
    print(f"Job radar running at {url}  (Ctrl+C to stop)")
    if switches.accounts():
        print("Accounts are on. Invite someone with: python -m radar invite")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
