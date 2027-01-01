"""A small stand-in for the Amplify backend, so tests/test_accounts.py runs anywhere in seconds, without Docker or AWS.
It answers only what radar/accounts.py asks. It proves nothing about migrations/: for that, run the same tests against the real
one (see test_accounts.py)."""

import http.server
import json
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlparse

KEY = "hpk_v1.local"


def stamp(v):
    return v.timestamp() if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()


class StandIn:
    def __init__(self):
        self.lock, self.users, self.sessions, self.mail = threading.RLock(), {}, {}, {}
        self.tables: dict = {"searches": [], "usage": [], "invites": [], "tries": [], "events": [], "limits": [], "settings": []}
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with outer.lock:
                    try:
                        code, out, cookie = outer.route(self, json.loads(body or b"null"))
                    except Exception as e:
                        code, out, cookie = 500, {"code": "BROKEN", "message": repr(e)}, None
                data = json.dumps(out, default=str).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                if cookie:
                    self.send_header("Set-Cookie", f"amplifygen3.session_token={cookie}; Path=/; HttpOnly")
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_DELETE = answer

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def route(self, h, a):
        u = urlparse(h.path)
        q, path, auth = parse_qs(u.query), u.path, h.headers.get("Authorization") or ""
        server = auth.startswith("AWS4-HMAC-SHA256") and "/amplifygen3/aws4_request" in auth
        if server and h.headers.get("Origin"):
            return 401, {"code": "LOCAL_SIGV4_FROM_BROWSER"}, None
        if not server and h.headers.get("apikey") != KEY:
            return 401, {"code": "invalid_credential"}, None
        if path.startswith("/rest/"):
            return self.rest(h.command, path[6:], q, a, h.headers.get("Prefer") or "", server, self.sessions.get(auth.removeprefix("Bearer jwt.")))
        cookie = re.search(r"amplifygen3\.session_token=([^;]+)", h.headers.get("Cookie") or "")
        me = self.sessions.get(cookie[1]) if cookie else None
        if path.startswith("/auth/admin/"):
            return self.admin(path[12:], q, a) if server else (403, {"code": "FORBIDDEN"}, None)
        if path == "/auth/sign-in/email":
            user = next((x for x in self.users.values() if x["email"] == a["email"] and x["password"] == a["password"]), None)
            return (200, {}, self.session(user["id"])) if user else (401, {"code": "INVALID_EMAIL_OR_PASSWORD"}, None)
        if path == "/auth/request-password-reset":
            for x in self.users.values():
                if x["email"] == a["email"]:
                    self.mail[a["email"]] = secrets.token_hex(12)
            return 200, {"status": True}, None
        if path == "/auth/reset-password":
            email = next((e for e, t in self.mail.items() if t == a["token"]), None)
            if not email:
                return 400, {"code": "INVALID_TOKEN"}, None
            del self.mail[email]
            user = next(x for x in self.users.values() if x["email"] == email)
            user["password"] = a["newPassword"]
            self.end(user["id"])
            return 200, {"status": True}, None
        if path == "/auth/get-session":
            return 200, {"user": {k: self.users[me][k] for k in ("id", "email", "name")}} if me else None, None
        if not me:
            return 401, {"code": "UNAUTHORIZED"}, None
        if path == "/auth/token":
            return 200, {"token": "jwt." + cookie[1]}, None
        if path == "/auth/sign-out":
            del self.sessions[cookie[1]]
            return 200, {"success": True}, None
        if path == "/auth/change-password":
            if self.users[me]["password"] != a["currentPassword"]:
                return 400, {"code": "INVALID_PASSWORD"}, None
            self.users[me]["password"] = a["newPassword"]
            self.end(me)
            return 200, {}, self.session(me)
        return 404, {"code": "NOT_FOUND"}, None

    def session(self, user):
        code = secrets.token_urlsafe(24) + "%2Bsigned%3D"  # comes percent-encoded, as Amplify's does
        self.sessions[code] = user
        return code

    def end(self, user):
        self.sessions = {k: v for k, v in self.sessions.items() if v != user}

    def admin(self, what, q, a):
        if what == "create-user":
            if any(x["email"] == a["email"] for x in self.users.values()):
                return 400, {"error": "user already exists; use another email"}, None
            i = secrets.token_hex(8)
            self.users[i] = {"id": i, **a}
            return 200, {"user": {"id": i}}, None
        if what == "list-users":
            want = q.get("searchValue", [""])[0]
            got = sorted((x for x in self.users.values() if want in x["email"]), key=lambda x: x["email"])
            at = int(q["offset"][0])
            return 200, {"users": [{k: x[k] for k in ("id", "email", "name")} for x in got[at : at + int(q["limit"][0])]], "total": len(got)}, None
        self.end(a["userId"])
        if what == "remove-user":
            del self.users[a["userId"]]
            self.tables["searches"] = [r for r in self.tables["searches"] if r["owner_id"] != a["userId"]]
            for r in self.tables["usage"]:
                r["owner_id"] = None if r["owner_id"] == a["userId"] else r["owner_id"]
        return 200, {"success": True}, None

    def rest(self, method, what, q, a, prefer, server, me):
        if what.startswith("rpc/"):
            return (200, getattr(self, what[4:])(**a), None) if server else (403, {"code": "42501"}, None)
        if not server and (what != "searches" or method != "GET" or not me):
            return (403 if me else 401), {"code": "42501"}, None
        rows = self.tables[what]
        if method == "POST":
            keys = {"searches": "slug", "invites": "code"}
            if what in keys and any(r[keys[what]] == a[keys[what]] for r in rows):
                return 409, {"code": "23505"}, None
            new = [
                {"used_at": None, "note": None, **x}
                if what == "invites"
                else {"at": datetime.now(timezone.utc), "id": len(rows) + 1, **x}
                if what == "events"
                else x
                for x in (a if isinstance(a, list) else [a])
            ]
            rows += new
            return 201, new, None

        def fits(r):
            for k, (v, *_) in q.items():
                if k in ("select", "order", "limit", "offset"):
                    continue
                op, _, x = v.partition(".")
                x, had = unquote(x), r[k]
                if op == "gt":
                    ok = had > int(x) if isinstance(had, int) else stamp(had) > stamp(x)
                else:
                    ok = {
                        "eq": str(had) == x,
                        "is": had is None,
                        "in": str(had) in x.strip("()").split(","),
                        "like": str(had).startswith(x.rstrip("*")),
                    }[op]
                if not ok:
                    return False
            return True

        got = [r for r in rows if fits(r) and (server or r["owner_id"] == me)]
        if q.get("order") == ["id.desc"]:
            got = got[::-1]
        if method == "GET" and "limit" in q:
            at = int(q.get("offset", ["0"])[0])
            got = got[at : at + int(q["limit"][0])]
        if method == "PATCH":
            for r in got:
                r.update(a)
        if method == "DELETE":
            self.tables[what] = [r for r in rows if r not in got]
        return 200, got if method == "GET" or "representation" in prefer else None, None

    # ---------- what migrations/ does in SQL ----------

    def radar_left(self, p_owner, p_kind, p_of):
        p_of = next((r["most"] for r in self.tables["limits"] if r["owner_id"] == p_owner and r["kind"] == p_kind), p_of)
        week = [r for r in self.tables["usage"] if r["owner_id"] == p_owner and r["kind"] == p_kind and stamp(r["at"]) > time.time() - 7 * 86400]
        good = [stamp(r["at"]) for r in week if not r["failed"]]
        n = 0 if len(week) >= p_of * 2 + 2 else max(0, p_of - len(good))
        return {"left": n, "of": p_of, "next": None if n else (min(good or [stamp(r["at"]) for r in week], default=0) + 7 * 86400) if p_of else None}

    def radar_spend(self, p_owner, p_slug, p_kind, p_of, p_all, p_take):
        o = p_owner or next((r["owner_id"] for r in self.tables["searches"] if r["slug"] == p_slug), None)
        if not o:
            return {"limit": "nobody"}
        if any(r["name"] == "paused" and r["value"] == "1" for r in self.tables["settings"]):
            return {"limit": "paused"}
        left = self.radar_left(o, p_kind, p_of)
        if not left["left"]:
            return {"limit": "person", "left": left}
        if p_kind == "run" and sum(r["kind"] == "run" and stamp(r["at"]) > time.time() - 86400 for r in self.tables["usage"]) >= p_all:
            return {"limit": "all"}
        if not p_take:
            return {"use": None}
        return {"use": self.used(o, p_kind)}

    def used(self, o, kind):
        new = {"slug": None, "state": "done", "beat": None, "finished": None, "lines": [], "error": None, "usd": 0, "credits": 0, "failed": False}
        self.tables["usage"].append({"id": len(self.tables["usage"]) + 1, "owner_id": o, "kind": kind, "at": datetime.now(timezone.utc), **new})
        return len(self.tables["usage"])

    def radar_begin(self, p_slug, p_kind, p_of, p_all):
        for r in self.tables["usage"]:
            if r["state"] in ("queued", "running") and stamp(r["beat"]) < time.time() - 180:
                r.update(state="failed", failed=True, finished=datetime.now(timezone.utc), error="It stopped without saying why.")
        if any(r["slug"] == p_slug and r["state"] in ("queued", "running") for r in self.tables["usage"]):
            return {"limit": "busy"}
        if p_kind == "more":
            o = next((r["owner_id"] for r in self.tables["searches"] if r["slug"] == p_slug), None)
            got = {"use": self.used(o, "more")} if o else {"limit": "nobody"}
        else:
            got = self.radar_spend(None, p_slug, p_kind, p_of, p_all, True)
        if got.get("use"):
            self.tables["usage"][got["use"] - 1].update(slug=p_slug, state="queued", beat=datetime.now(timezone.utc))
        return got

    def radar_try(self, p_email, p_address):
        t = self.tables["tries"] = [r for r in self.tables["tries"] if stamp(r["at"]) > time.time() - 900]
        if sum(r["who"] == p_email for r in t) >= 10 or sum(r["who"] == p_address for r in t) >= 50:
            return False
        t += [{"who": w, "at": datetime.now(timezone.utc)} for w in (p_email, p_address)]
        return True
