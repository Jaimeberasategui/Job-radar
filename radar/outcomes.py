"""What happened to the applications: applied -> got a reply -> interview -> offer, from the results page's tracker.

  python -m radar outcomes <name>

The page saves the tracker to people/<name>/data/tracker.json (in the app). Same counting rules as the page.
"""

import json
from pathlib import Path

STAGES = [("applied", "Applied"), ("replied", "Got a reply"), ("interview", "Interview"), ("offer", "Offer")]
RANK = {"applied": 1, "replied": 2, "interview": 3, "offer": 4}


def reached(t, stage):
    """A stage counts once it was ever set, or a later one is set now. Rejected means it was applied to."""
    return bool((t.get("hist") or {}).get(stage)) or RANK.get(t.get("status"), 0) >= RANK[stage] or (stage == "applied" and t.get("status") == "rejected")


def news(before, after):
    """What somebody has just done: saved a role, applied, got a reply... One word each, without saying for which role."""
    out = []
    for jid, t in after.items():
        old = before.get(jid) or {}
        if t.get("saved") and not old.get("saved"):
            out.append("saved")
        if t.get("status") in RANK and t["status"] != old.get("status"):
            out.append(t["status"])
    return out


def summary(tracker, top15=()):
    tops = {str(t["id"]): t for t in top15}
    rows = []
    for jid, t in tracker.items():
        p = tops.get(str(jid))
        ch = (p or {}).get("changes") or {}
        # a change the person undid ("on": False) doesn't count; older results have no switch
        tailored = bool(p and p.get("tailor") and any(c.get("on", True) for c in (ch.get("reworded") or []) + (ch.get("reordered") or [])))
        rows.append({**t, "pick": t.get("pick", bool(p)), "cv": t.get("cv") or ("tailored" if tailored else "standard")})
    applied = [t for t in rows if reached(t, "applied")]

    def counts(group):
        return {s: sum(1 for t in group if reached(t, s)) for s, _ in STAGES}

    groups = {
        "tailored CV": [t for t in applied if t["cv"] == "tailored"],
        "standard CV": [t for t in applied if t["cv"] != "tailored"],
        "15 picks": [t for t in applied if t["pick"]],
        "other roles": [t for t in applied if not t["pick"]],
    }
    return {"all": counts(applied), "groups": {k: counts(g) for k, g in groups.items() if g}}


def pct(k, n):
    return f"{round(k / n * 100)}%" if n else "-"


def report(pdir):
    data = Path(pdir) / "data"
    try:
        tracker = json.loads((data / "tracker.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tracker = {}
    try:
        top15 = json.loads((data / "top15.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        top15 = []
    s = summary(tracker, top15)
    n = s["all"]["applied"]
    if not n:
        print(
            "No applications tracked yet. On your results page, set a role's status to Applied, then Got a reply,\n"
            "Interviewing or Offer as things happen. (The page saves it here when opened from `python -m radar app`.)"
        )
        return s
    print("  ".join(f"{label}: {s['all'][k]}" + (f" ({pct(s['all'][k], n)})" if k != "applied" else "") for k, label in STAGES))
    print(f"\n{'':14}{'sent':>6}{'reply':>8}{'interview':>11}")
    for g, c in s["groups"].items():
        print(f"{g:14}{c['applied']:>6}{pct(c['replied'], c['applied']):>8}{pct(c['interview'], c['applied']):>11}")
    if n < 10:
        print("\nFewer than 10 applications: the rates will still move a lot.")
    return s
