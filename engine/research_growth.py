"""Headcount growth research via treg (companyenrich.companies.workforce, ~$0.0098 per hit, 404 free).

  python research_growth.py "Company=domain.com" "Other Co=other.io" ...

Writes/merges data/growth.json {company: {employees, employees_12m_ago, growth_12m_pct, as_of, domain, source}}.
Skips companies researched in the last 60 days. Also stores the domain in data/companies.json.
"""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import costs  # noqa: E402
from common import DATA as PERSON  # noqa: E402  (growth and companies are shared by everyone)
from common import SHARED as DATA  # noqa: E402
from common import treg_bin  # noqa: E402

TREG = treg_bin()


def lookup(pair):
    name, domain = pair
    proc = subprocess.run(
        [TREG, "--json", "call", "companyenrich.companies.workforce", "--query", f"domain={domain}"],
        capture_output=True,
        timeout=90,
        env={**os.environ, "TREG_NO_AUTO_UPDATE": "1"},
    )
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    try:
        doc = json.loads(out.splitlines()[-1])
    except Exception:
        return name, domain, None, 0, f"unparseable: {out[:120]}"
    cost = (doc.get("_treg") or {}).get("charged_micro") or 0
    res = doc.get("result") or {}
    hist = [h for h in (res.get("history") or []) if h.get("observedEmployeeCount")]
    if not hist:
        return name, domain, None, cost, f"no data (HTTP {(doc.get('_treg') or {}).get('http_status')})"
    hist.sort(key=lambda h: h["date"])
    now, old = hist[-1], hist[0]
    n, o = now["observedEmployeeCount"], old["observedEmployeeCount"]
    months = max(
        1,
        (date.fromisoformat(now["date"]).year - date.fromisoformat(old["date"]).year) * 12
        + date.fromisoformat(now["date"]).month
        - date.fromisoformat(old["date"]).month,
    )
    pct = round((n - o) / o * 100 * (12 / months), 1) if o else None
    return (
        name,
        domain,
        {
            "employees": n,
            "employees_12m_ago": o,
            "months_compared": months,
            "growth_12m_pct": pct,
            "as_of": now["date"],
            "domain": domain,
            "source": "companyenrich via treg",
            "checked": date.today().isoformat(),
        },
        cost,
        None,
    )


def main():
    pairs = [a.split("=", 1) for a in sys.argv[1:] if "=" in a]
    gpath, cpath = DATA / "growth.json", DATA / "companies.json"
    growth = json.loads(gpath.read_text(encoding="utf-8")) if gpath.exists() else {}
    companies = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
    todo = []
    for name, dom in pairs:
        g = growth.get(name)
        if g and g.get("checked") and (date.today() - date.fromisoformat(g["checked"])).days < 60:
            continue
        todo.append((name, dom))
    spent = 0
    with ThreadPoolExecutor(max_workers=5) as pool:
        for name, dom, rec, cost, err in pool.map(lookup, todo):
            spent += cost
            if rec:
                growth[name] = rec
                print(f"{name:<22} {dom:<22} {rec['employees']:>6} emp  {rec['growth_12m_pct']:+.0f}%/yr  (as of {rec['as_of']})")
            else:
                print(f"{name:<22} {dom:<22} -- {err}")
            companies.setdefault(name, {"type": "other", "note": ""})["domain"] = dom
    gpath.write_text(json.dumps(growth, ensure_ascii=False, indent=1), encoding="utf-8")
    cpath.write_text(json.dumps(companies, ensure_ascii=False, indent=0), encoding="utf-8")
    if spent:
        costs.add(PERSON, "company growth (treg)", spent / 1e6)
    print(f"researched {len(todo)} (skipped {len(pairs) - len(todo)} cached), cost ${spent / 1e6:.4f}")


if __name__ == "__main__":
    main()
