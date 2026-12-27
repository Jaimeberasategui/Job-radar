"""LinkedIn startup-jobs fetcher (via treg), driven by people/<slug>/data/profile.json.

Step 1 of the pipeline:  python fetch_jobs.py --person <slug>
  - runs a matrix of role x location LinkedIn searches through treg (crawl4ai, ~$0.00045/search)
  - writes data/raw.json (all unique postings from this run)
  - writes data/unknown_companies.json (companies not yet classified in data/companies.json)

Then the agent classifies unknown companies into data/companies.json and runs build.py.
"""

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import costs  # noqa: E402
from common import DATA, SHARED, load, profile, treg_bin  # noqa: E402

ENDPOINT = "crawl4ai.linkedin.search.jobs"
MAX_COST_PER_CALL = "0.01"
BUDGET_USD = 0.10  # hard stop for one run
P = profile()
# (label, linkedin location string, queries, query suffix) from the person's profile
SEARCHES = [(l["label"], l["linkedin"], P["queries_" + l.get("queries", "core")], l.get("suffix", "")) for l in P["locations"]]
TREG = treg_bin()


def search(task):
    region, location, query = task
    body = {"query": query, "location": location, "posted": "week", "limit": 25}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(body, fh)
        path = fh.name
    try:
        proc = subprocess.run(
            [TREG, "--json", "call", ENDPOINT, "--data", f"@{path}", "--header", f"X-Treg-Route-Max-Cost: {MAX_COST_PER_CALL}"],
            capture_output=True,
            timeout=120,
            env={**os.environ, "TREG_NO_AUTO_UPDATE": "1"},
        )
    except subprocess.TimeoutExpired:
        return task, [], 0, "timeout"
    finally:
        os.unlink(path)
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    try:
        doc = json.loads(out.splitlines()[-1]) if out else {}
    except json.JSONDecodeError:
        return task, [], 0, f"unparseable output: {out[:200]}"
    meta = doc.get("_treg", {})
    cost = meta.get("charged_micro") or 0
    status = meta.get("http_status")
    result = doc.get("result") or {}
    rows = result.get("rows") if isinstance(result, dict) else None
    if status and status >= 400:
        return task, [], cost, f"HTTP {status}: {str(result)[:200]}"
    return task, rows or [], cost, None


def main():
    tasks = [(region, loc, role + suffix) for region, loc, roles, suffix in SEARCHES for role in roles]
    print(f"Running {len(tasks)} LinkedIn searches via treg ({ENDPOINT})...")
    jobs, spent, errors = {}, 0, []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for (region, loc, query), rows, cost, err in pool.map(search, tasks):
            spent += cost
            if err:
                errors.append(f"{region} / {query}: {err}")
                continue
            for r in rows:
                jid = str(r.get("job_id") or r.get("url"))
                if not jid:
                    continue
                if jid in jobs:
                    jobs[jid]["queries"].append(query)
                    continue
                jobs[jid] = {**r, "region": region, "queries": [query]}
            if spent / 1e6 > BUDGET_USD:
                errors.append(f"budget ${BUDGET_USD} reached, stopped early")
                break

    run = {
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "searches": len(tasks),
        "cost_usd": round(spent / 1e6, 5),
        "errors": errors,
        "jobs": list(jobs.values()),
    }
    (DATA / "raw.json").write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")

    costs.add(DATA, "search LinkedIn (treg)", spent / 1e6)

    known = load(SHARED / "companies.json", {})
    unknown = {}
    for j in jobs.values():
        name = (j.get("company") or "").strip()
        if name and name not in known and name not in unknown:
            unknown[name] = {
                "industry": j.get("industries"),
                "sample_title": j.get("title"),
                "snippet": (j.get("description") or "")[:300],
            }
    (DATA / "unknown_companies.json").write_text(json.dumps(unknown, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"Unique jobs: {len(jobs)} | cost ${run['cost_usd']} | unknown companies: {len(unknown)}")
    for e in errors:
        print("  !", e)


if __name__ == "__main__":
    main()
