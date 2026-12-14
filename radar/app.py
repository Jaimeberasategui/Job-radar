"""The radar as a local app: upload a CV, answer six questions, watch it run, open the results.

  python -m radar app            -> http://localhost:8770

Runs only on this computer (bound to 127.0.0.1). Each person's files stay in people/<name>/.
Steps run one at a time per person as `python -m radar init|run`, so the app and the command line do the same thing.
"""
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
WEB = ROOT / "web"
PEOPLE = ROOT / "people"
MAX_CV = 10 * 1024 * 1024
STEPS = [  # (marker printed by `radar run`, label shown in the app)
    ("fetch_jobs.py", "Searching LinkedIn for roles"),
    ("build.py --candidates", "Scoring every post on your match matrix"),
    ("classify companies", "Sorting startups from corporates"),
    ("research_growth.py", "Checking which companies are growing"),
    ("pick the 15", "Picking your 15 and tailoring your CV"),
    ("cv_render.py", "Printing your tailored CVs"),
    ("enrich_site.py", "Placing companies on the map"),
    ("site.py", "Building your page"),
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


def start(slug, kind, *extra):
    """Run `python -m radar <kind> <slug> ...` in the background and keep its output."""
    with LOCK:
        j = JOBS.get(slug)
        if j and j["proc"] and j["proc"].poll() is None:
            return False
        args = [sys.executable, "-u", "-m", "radar", kind, slug, *extra]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        proc = subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", env=env)
        JOBS[slug] = {"proc": proc, "kind": kind, "lines": [], "started": time.time()}
        set_state(slug, stage="reading" if kind == "init" else "running", error=None)
    threading.Thread(target=_pump, args=(slug, proc, kind), daemon=True).start()
    return True


def _pump(slug, proc, kind):
    log = pdir(slug) / "data" / "app_log.txt"
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"\n=== {kind} {time.strftime('%Y-%m-%d %H:%M')} ===\n")
        for line in proc.stdout:
            JOBS[slug]["lines"].append(line.rstrip())
            f.write(line)
            f.flush()
    code = proc.wait()
    lines = JOBS[slug]["lines"]
    if code:
        msg = next((l for l in reversed(lines) if l.strip()), f"stopped (exit {code})")
        set_state(slug, stage="error", error=msg[-400:], failed=kind)
        return
    if kind == "init":
        st = set_state(slug, stage="questions", read=True)
        if st.get("answered"):
            a = read_json(pdir(slug) / "data" / "answers.json", {}) or {}
            from radar.steps import apply_answers
            apply_answers(pdir(slug), a)
            start(slug, "run")
    else:
        set_state(slug, stage="done", finished=time.time())


def progress(slug):
    j = JOBS.get(slug)
    lines = j["lines"] if j else []
    text = "\n".join(lines)
    seen = [i for i, (marker, _) in enumerate(STEPS) if marker in text]
    last = seen[-1] if seen else -1
    finished = not (j and j["proc"] and j["proc"].poll() is None) and j and j["proc"].returncode == 0
    done = [l for i, (_, l) in enumerate(STEPS) if i < last or (finished and i <= last)]
    current = None if finished or last < 0 else STEPS[last][1]
    return {"done": done, "current": current, "steps": [l for _, l in STEPS],
            "tail": [l for l in lines if l.strip()][-6:],
            "running": bool(j and j["proc"] and j["proc"].poll() is None)}


def person_view(slug):
    d = pdir(slug)
    P = read_json(d / "data" / "profile.json", {}) or {}
    st = read_json(state_path(slug), {}) or {}
    if not st and (d / "site" / "index.html").exists():
        st = {"stage": "done"}
    return {
        "slug": slug, "state": st, "progress": progress(slug), "has_site": (d / "site" / "index.html").exists(),
        "has_scan": (d / "data" / "raw.json").exists(),
        "profile": {k: P.get(k) for k in ("name", "first_name", "looking_for", "level", "years_experience",
                                         "languages_label", "role_labels", "role_suggestions", "buckets",
                                         "currency", "employer_hint")},
        "places": [{"label": l["label"], "bucket": l["bucket"]}
                   for l in P.get("locations_suggested", P.get("locations", []))],
        "answers": read_json(d / "data" / "answers.json"),
    }


class Handler(http.server.SimpleHTTPRequestHandler):
    server_version = "radar"

    def log_message(self, fmt, *args):
        if "/api/" in self.path and "state" in self.path:
            return
        sys.stderr.write("  " + fmt % args + "\n")

    def translate_path(self, path):
        p = unquote(urlparse(path).path)
        m = re.match(r"^/p/([a-z0-9][a-z0-9_-]{0,40})(/.*)?$", p)
        if m:
            base, rest = PEOPLE / m.group(1) / "site", m.group(2) or "/"
        else:
            base, rest = WEB, ("/app.html" if p in ("/", "") else p)
            if rest.lstrip("/") not in ("app.html",):
                return str(WEB / "__none__")
        target = (base / rest.lstrip("/")).resolve()
        if base.resolve() not in target.parents and target != base.resolve():
            return str(WEB / "__none__")
        if target.is_dir():
            target = target / "index.html"
        return str(target)

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        if self.path.startswith("/p/") and self.path.split("?")[0].endswith(("jobs.json", ".html", "/")):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/p" or re.fullmatch(r"/p/[^/]+", u.path):
            self.send_response(301)
            self.send_header("Location", u.path.rstrip("/") + "/")
            self.end_headers()
            return
        if not u.path.startswith("/api/"):
            return super().do_GET()
        try:
            if u.path == "/api/people":
                out = []
                for d in sorted(PEOPLE.iterdir()) if PEOPLE.exists() else []:
                    if not d.is_dir() or d.name in ("example", "_check") or not (d / "cv.pdf").exists():
                        continue
                    if True:
                        P = read_json(d / "data" / "profile.json", {}) or {}
                        st = read_json(d / "data" / "app_state.json", {}) or {}
                        out.append({"slug": d.name, "name": P.get("name") or d.name, "has_site": (d / "site" / "index.html").exists(),
                                    "stage": st.get("stage") or ("done" if (d / "site" / "index.html").exists() else "")})
                return self.send_json({"people": out})
            m = re.fullmatch(r"/api/state/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if m and pdir(m.group(1)).exists():
                return self.send_json(person_view(m.group(1)))
            return self.send_json({"error": "not found"}, 404)
        except ValueError as e:
            return self.send_json({"error": str(e)}, 400)

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_CV:
            return self.send_json({"error": "The file is over 10 MB."}, 413)
        body = self.rfile.read(n)
        try:
            if u.path == "/api/upload":
                if not body.startswith(b"%PDF"):
                    return self.send_json({"error": "That isn't a PDF. Export your CV as PDF and try again."}, 400)
                slug = slug_of((q.get("name") or ["me"])[0])
                d = pdir(slug)
                if JOBS.get(slug) and JOBS[slug]["proc"] and JOBS[slug]["proc"].poll() is None:
                    return self.send_json({"error": f"{slug} is already running."}, 409)
                (d / "data").mkdir(parents=True, exist_ok=True)
                (d / "cv.pdf").write_bytes(body)
                state_path(slug).write_text("{}", encoding="utf-8")
                start(slug, "init", "--cv", str(d / "cv.pdf"))
                return self.send_json({"slug": slug})
            m = re.fullmatch(r"/api/(answers|rerun|retry)/([a-z0-9][a-z0-9_-]{0,40})", u.path)
            if not m or not pdir(m.group(2)).exists():
                return self.send_json({"error": "not found"}, 404)
            action, slug = m.groups()
            d = pdir(slug)
            if action == "answers":
                a = json.loads(body or b"{}")
                (d / "data" / "answers.json").write_text(json.dumps(a, ensure_ascii=False, indent=1), encoding="utf-8")
                reading = slug in JOBS and JOBS[slug]["kind"] == "init" and JOBS[slug]["proc"].poll() is None
                st = set_state(slug, answered=True, **({} if reading else {"read": (d / "data" / "profile.json").exists()}))
                if st.get("read") and (d / "data" / "profile.json").exists():
                    from radar.steps import apply_answers
                    apply_answers(d, a)
                    extra = ["--skip-scan"] if a.get("reuse_scan") and (d / "data" / "raw.json").exists() else []
                    start(slug, "run", *extra)
                return self.send_json(person_view(slug))
            if action == "retry":
                st = read_json(state_path(slug), {}) or {}
                if st.get("failed") == "init" or not (d / "data" / "profile.json").exists():
                    start(slug, "init", "--cv", str(d / "cv.pdf"))
                else:
                    start(slug, "run", *(["--skip-scan"] if (d / "data" / "raw.json").exists() and q.get("skip") else []))
                return self.send_json(person_view(slug))
            return self.send_json({"error": "unknown"}, 400)
        except (ValueError, json.JSONDecodeError) as e:
            return self.send_json({"error": str(e)}, 400)


def serve(port=8770, open_browser=True):
    PEOPLE.mkdir(exist_ok=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://localhost:{port}/"
    print(f"Job radar running at {url}  (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
