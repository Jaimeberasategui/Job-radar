"""The page of whoever runs the app: who uses it, what it costs, and the brakes. Only for the email in RADAR_ADMIN (accounts.is_admin).

It shows that somebody searched, opened jobs or applied. Never their CV, their answers or which jobs: those aren't in the tables read
here, and nothing here opens a person's folder.
"""

import time
from collections import Counter, defaultdict
from urllib.parse import quote

from . import accounts

DAY = 86400
TABLES = {
    "usage": "id,owner_id,kind,at,failed,state,beat,finished,lines,error,usd,credits",
    "events": "owner_id,kind",
}


def rows(table, since):
    """Every row since then. The database gives at most 1,000 at a time."""
    out: list = []
    while True:
        ask = f"/rest/{table}?select={TABLES[table]}&at=gt.{quote(accounts.stamp(since))}&order=id&limit=1000&offset={len(out)}"
        got = accounts.ask("GET", ask, server=True)[0]
        out += got
        if len(got) < 1000:
            return out


def table(name):
    return accounts.ask("GET", f"/rest/{name}?select=*&limit=1000", server=True)[0]


def month_start():
    t = time.gmtime()
    return -(time.time() % DAY) - (t.tm_mday - 1) * DAY


def overview():
    """Everything the page shows."""
    now, usual, month = time.time(), accounts.limits(), month_start()
    use = rows("usage", min(-30 * DAY, month))
    for r in use:
        r["at"], r["usd"] = accounts.seconds(r["at"]), float(r["usd"])
        r["state"] = "failed" if r["state"] in ("queued", "running") and not accounts.going(r) else r["state"]
    did: dict = defaultdict(Counter)
    for e in rows("events", -30 * DAY):
        did[e["owner_id"]][e["kind"]] += 1
    own: dict = defaultdict(dict)
    for x in table("limits"):
        own[x["owner_id"]][x["kind"]] = x["most"]
    mine: dict = defaultdict(list)
    for r in use:
        mine[r["owner_id"]].append(r)
    people, names = [], {}
    for u in accounts.users():
        names[u["id"]] = u.get("name") or u["email"]
        runs = [r for r in mine[u["id"]] if r["kind"] == "run"]
        people.append(
            {
                "id": u["id"],
                "name": names[u["id"]],
                "email": u["email"],
                "you": accounts.is_admin(u),
                "joined": accounts.seconds(u["createdAt"]) if u.get("createdAt") else None,
                "last": max((r["at"] for r in runs), default=None),
                "used": sum(not r["failed"] and r["at"] > now - 7 * DAY for r in runs),
                "most": own[u["id"]].get("run", usual["run"]),
                "searches": sum(not r["failed"] for r in runs),
                "usd": round(sum(r["usd"] for r in mine[u["id"]]), 4),
                "did": dict(did[u["id"]]),
            }
        )
    this = [r for r in use if r["at"] > now + month]
    return {
        "paused": any(s["name"] == "paused" and s["value"] == "1" for s in table("settings")),
        "limits": usual,
        "today": sum(r["kind"] == "run" and r["at"] > now - DAY for r in use),
        "month": {
            "usd": round(sum(r["usd"] for r in this), 4),
            "credits": sum(r["credits"] for r in this),
            "searches": sum(r["kind"] == "run" and r["state"] == "done" for r in this),
            "failed": sum(r["state"] == "failed" for r in this),
        },
        "people": sorted(people, key=lambda p: p["last"] or 0, reverse=True),
        "runs": [
            {
                "id": r["id"],
                "who": names.get(r["owner_id"], "Closed account"),
                "kind": r["kind"],
                "state": r["state"],
                "at": r["at"],
                "seconds": round((accounts.seconds(r["finished"]) if r["finished"] else now) - r["at"]) if r["state"] != "failed" or r["finished"] else None,
                "step": step(r["lines"]) if r["state"] == "running" else None,
                "error": r["error"],
                "usd": r["usd"],
                "credits": r["credits"],
            }
            for r in reversed(use[-60:])
        ],
        "invites": sorted(
            ({"id": i["code"], "note": i["note"], "used": bool(i["used_at"]), "expires": accounts.seconds(i["expires"])} for i in table("invites")),
            key=lambda i: i["expires"],
            reverse=True,
        ),
    }


def step(lines):
    """The step it is on, as the person sees it."""
    from .app import STEPS

    now = [label for marker, label in STEPS if any(marker in line for line in lines)]
    return now[-1] if now else "Starting"


def act(a):
    """What the page's buttons do. Returns what changed."""
    do = a.get("do")
    if do == "invite":
        note = " ".join(str(a.get("note") or "").split())[:60] or None
        return {"link": f"{accounts.site()}/join?code={accounts.new_invite(note=note)}"}
    if do == "uninvite":
        accounts.ask("DELETE", f"/rest/invites?code=eq.{accounts.sha_only(a.get('id'))}&used_at=is.null", server=True)
    elif do == "pause":
        on = "1" if a.get("on") is True else "0"
        accounts.ask("DELETE", "/rest/settings?name=eq.paused", server=True)
        accounts.ask("POST", "/rest/settings", {"name": "paused", "value": on}, server=True)
    elif do == "limit":
        most, who = a.get("most"), str(a.get("id") or "")
        if type(most) is not int or not 0 <= most <= 100:
            raise accounts.AccountError("Choose a number from 0 to 100.")
        if not any(u["id"] == who for u in accounts.users()):
            raise accounts.AccountError("That account doesn't exist any more.")
        accounts.ask("DELETE", f"/rest/limits?owner_id=eq.{quote(who, safe='')}&kind=eq.run", server=True)
        accounts.ask("POST", "/rest/limits", {"owner_id": who, "kind": "run", "most": most}, server=True)
    else:
        raise accounts.AccountError("Unknown action.")
    return {"ok": True}
