"""Accounts for when several people use the same app: who is signed in, whose results are whose, and how much each may search.

Off by default. `python -m radar app --accounts` (or RADAR_ACCOUNTS=1 in .env) turns it on. People join with an invitation
(`python -m radar invite`), because every search costs the person who runs the app real money.

Sign-in and the database are AWS Amplify's (amplify.jsonc, migrations/). No password is kept or seen by anything here beyond
passing it on. The browser never talks to Amplify: this server does, in one of two ways.
  as the person   with their session, to know who they are and to read the list of their own searches. The database's own rules
                  decide which rows come back, so a mistake here can't show somebody else's.
  as the server   signed with AWS credentials, for invitations, new accounts and counting searches.

Where the backend is comes from AMPLIFY_BACKEND_URL and AMPLIFY_BACKEND_PUBLISHABLE_KEY, which Amplify sets. On your own computer
they are read from amplify.local.json while `aws amplifygen3 local run` runs, and any credentials do.
"""

import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse

ROOT = Path(__file__).resolve().parent.parent
SESSION = 30 * 86400  # as in amplify.jsonc
INVITE = 14 * 86400
FRESH = 30  # seconds before asking Amplify again whether a session still counts
KINDS = {"run": "searches", "init": "CV readings", "add": "added jobs"}
SEEN: dict = {}  # sha of a session -> (when, person)
LOCK = threading.Lock()


class AccountError(ValueError):
    """Something the person can put right. The message is written for them."""


class Limit(AccountError):
    """They have used what they may use for now."""


class Down(AccountError):
    """Amplify can't be reached or refused this server. Nothing the person can do."""


class Refused(Exception):
    """Amplify said no: its status and its code for why."""

    def __init__(self, status, code, message=""):
        super().__init__(f"{status} {code} {message}".strip())
        self.status, self.code = status, code


def limits():
    """How many of each a person may start in 7 days, and how many searches everyone together may start in a day."""

    def number(name, usual):
        v = os.environ.get(name, "")
        return int(v) if v.isdigit() else usual

    return {
        "run": number("RADAR_LIMIT_SEARCHES", 3),
        "init": number("RADAR_LIMIT_CVS", 5),
        "add": number("RADAR_LIMIT_JOBS", 10),
        "all": number("RADAR_LIMIT_ALL", 10),
    }


def is_admin(person):
    """The person who runs the app, named by email in RADAR_ADMIN. Make that account before inviting anybody else."""
    return (person or {}).get("email", "").lower() in {e.strip().lower() for e in os.environ.get("RADAR_ADMIN", "").split(",") if e.strip()}


# ---------- talking to Amplify ----------


def backend():
    """(address, public key) of the Amplify backend."""
    url, key = os.environ.get("AMPLIFY_BACKEND_URL"), os.environ.get("AMPLIFY_BACKEND_PUBLISHABLE_KEY")
    if not url:
        try:
            url = json.loads((ROOT / "amplify.local.json").read_text(encoding="utf-8"))["local"]["endpoint"]
        except (OSError, ValueError, KeyError, TypeError):
            raise Down("Sign-in isn't running. Start it with: aws amplifygen3 local run") from None
    if not url.startswith("https://") and urlparse(url).hostname not in ("localhost", "127.0.0.1"):
        raise Down("AMPLIFY_BACKEND_URL has to start with https://")
    # by number: Windows first tries "localhost" where nothing listens, which adds two seconds to every request
    return url.rstrip("/").replace("http://localhost", "http://127.0.0.1"), key or "hpk_v1.local"


def site():
    return os.environ.get("RADAR_URL", "http://localhost:8770").rstrip("/")


def signature(method, url, body, headers):
    """The headers that prove this is the server, made from its AWS credentials."""
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.credentials import Credentials
    from botocore.session import Session

    if urlparse(url).scheme == "http":  # the local backend: it takes any signature
        credentials, region = Credentials("local", "local"), "local"
    else:
        s = Session()
        credentials, region = s.get_credentials(), os.environ.get("AWS_REGION") or s.get_config_variable("region")
        if not credentials or not region:
            raise Down("This server has no AWS credentials or region, so it can't reach Amplify.")
        credentials = credentials.get_frozen_credentials()
    r = AWSRequest(method, url, headers=headers, data=body)
    SigV4Auth(credentials, "amplifygen3", region).add_auth(r)
    return dict(r.headers)


def ask(method, path, data=None, session=None, token=None, server=False):
    """One request. Returns (answer, session cookie if it set one). Raises Refused or Down."""
    base, key = backend()
    url, body = base + path, None if data is None else json.dumps(data).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json", "Prefer": "return=representation"}
    if server:
        headers = signature(method, url, body, headers)
    else:
        headers |= {"apikey": key, "Origin": site()}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if session:
            headers["Cookie"] = f"{'__Host-' if url.startswith('https') else ''}amplifygen3.session_token={session}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, body, headers, method=method), timeout=20) as r:
            text, cookies = r.read(), r.headers.get_all("Set-Cookie") or []
    except urllib.error.HTTPError as e:
        try:
            said = json.loads(e.read() or b"{}")
        except ValueError:
            said = {}
        said = said if isinstance(said, dict) else {}
        said = said["error"] if isinstance(said.get("error"), dict) else said
        code = str(said.get("code") or "")
        if e.code == 429:
            raise AccountError("Too many attempts. Wait a few minutes and try again.") from None
        if e.code >= 500 or code == "invalid_credential" and not session and not token:
            raise Down("Sign-in isn't available right now. Try again in a few minutes.") from e
        raise Refused(e.code, code, str(said.get("message") or said.get("error") or "")) from None
    except OSError as e:
        raise Down("Sign-in isn't available right now. Try again in a few minutes.") from e
    new = next((m[1] for c in cookies if (m := re.match(r"(?:__(?:Host|Secure)-)?amplifygen3\.session_token=([^;]+)", c))), None)
    return json.loads(text) if text else None, new


def call(function, **args):
    """A database function in migrations/, as the server."""
    return ask("POST", f"/rest/rpc/{function}", args, server=True)[0]


def sha(code):
    return hashlib.sha256(str(code).encode()).hexdigest()


def sha_only(v):
    """One of our own hashes, as it goes into an address, or nothing that matches."""
    return v if re.fullmatch(r"[0-9a-f]{64}", str(v or "")) else "none"


def forget(session=None, user=None):
    with LOCK:
        for k in [k for k, (_, p) in SEEN.items() if k == sha(session or "") or p["id"] == user]:
            del SEEN[k]


def clean_email(email):
    email = str(email or "").strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s.]+", email):
        raise AccountError("Enter your email address, such as alex@example.com.")
    return email


def clean_password(password):
    if not isinstance(password, str) or not 10 <= len(password) <= 128:
        raise AccountError("Choose a password of 10 to 128 characters.")
    return password


# ---------- signing in and out ----------


def stamp(ahead=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + ahead))


def new_invite(lasts=INVITE, note=None):
    """A code that makes one account."""
    code = secrets.token_urlsafe(24)
    ask("POST", "/rest/invites", {"code": sha(code), "expires": stamp(lasts), "note": note}, server=True)
    return code


def _session(path, data, **how):
    session = ask("POST", path, data, **how)[1]
    if not session:
        raise Down("Sign-in isn't available right now. Try again in a few minutes.")
    return session


def sign_up(email, name, password, invite):
    email, password = clean_email(email), clean_password(password)
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise AccountError("Enter your name.")
    now = quote(stamp())
    this = f"/rest/invites?code=eq.{sha(invite)}"
    # marked as used first, in one step, so the same link can't make two accounts at once
    if not ask("PATCH", f"{this}&used_at=is.null&expires=gt.{now}&select=code", {"used_at": "now"}, server=True)[0]:
        raise AccountError("This invitation has been used or has expired. Ask for a new one.")
    try:
        ask("POST", "/auth/admin/create-user", {"email": email, "name": name, "password": password}, server=True)
    except Exception as e:
        ask("PATCH", this, {"used_at": None}, server=True)
        if isinstance(e, Refused) and any(u["email"] == email for u in users(email)):
            raise AccountError("There is already an account with that email. Sign in instead.") from None
        raise
    return _session("/auth/sign-in/email", {"email": email, "password": password})


def sign_in(email, password, address=""):
    email = clean_email(email)
    who = ["e:" + sha(email), "a:" + sha(address)]
    if not call("radar_try", p_email=who[0], p_address=who[1]):
        raise AccountError("Too many attempts. Wait 15 minutes and try again.")
    try:
        session = _session("/auth/sign-in/email", {"email": email, "password": str(password or "")[:200]})
    except Refused:
        raise AccountError("That email and password don't match.") from None
    ask("DELETE", f"/rest/tries?who=in.({','.join(who)})", server=True)
    return session


def who(session):
    """The person this session belongs to: {id, email, name, slugs}, or None. Asked again every FRESH seconds."""
    if not re.fullmatch(r"[\w.%~+/=-]{10,2000}", session or ""):
        return None
    key = sha(session)
    with LOCK:
        when, person = SEEN.get(key) or (0, None)
    if person and time.time() - when < FRESH:
        return person
    try:
        got = (ask("GET", "/auth/get-session", session=session)[0] or {}).get("user")
        if not got:
            forget(session)
            return None
        token = ask("GET", "/auth/token", session=session)[0]["token"]
        mine = ask("GET", "/rest/searches?select=slug&order=slug", token=token)[0]
    except Refused:
        forget(session)
        return None
    person = {"id": got["id"], "email": got["email"], "name": got.get("name") or got["email"], "slugs": [r["slug"] for r in mine]}
    with LOCK:
        for k in [k for k, (t, _) in SEEN.items() if time.time() - t > FRESH]:
            del SEEN[k]
        SEEN[key] = (time.time(), person)
    return person


def sign_out(session):
    forget(session)
    try:
        ask("POST", "/auth/sign-out", {}, session=session)
    except Refused:
        pass  # it had ended already


def change_password(session, user, old, new):
    """Every other device has to sign in again."""
    new = clean_password(new)
    try:
        got = _session("/auth/change-password", {"currentPassword": str(old or ""), "newPassword": new, "revokeOtherSessions": True}, session=session)
    except Refused:
        raise AccountError("That isn't your current password.") from None
    forget(session, user)
    return got


def send_reset(email):
    """Amplify emails a link to choose a new password. Says the same whether or not there is an account."""
    ask("POST", "/auth/request-password-reset", {"email": clean_email(email), "redirectTo": site() + "/reset"})


def reset_password(token, new):
    new = clean_password(new)
    try:
        ask("POST", "/auth/reset-password", {"token": str(token or ""), "newPassword": new})
    except Refused:
        raise AccountError("This link has been used or has expired. Ask for a new one.") from None
    with LOCK:
        SEEN.clear()  # the answer doesn't say whose it was


def delete(person, password, erase):
    """Close the account. `erase(slugs)` removes the person's files first: if that fails, the account stays."""
    try:
        sign_in(person["email"], password)
    except Down:
        raise
    except AccountError as e:
        raise AccountError("That isn't your current password." if "match" in str(e) else str(e)) from None
    erase([r["slug"] for r in ask("GET", f"/rest/searches?select=slug&owner_id=eq.{quote(person['id'])}", server=True)[0]])
    # what it cost stays in the totals, without saying whose it was
    ask("PATCH", f"/rest/usage?owner_id=eq.{quote(person['id'])}", {"slug": None, "lines": [], "error": None}, server=True)
    ask("POST", "/auth/admin/remove-user", {"userId": person["id"]}, server=True)
    forget(user=person["id"])


# ---------- whose results are whose ----------


def give(slug, user):
    """These results are this person's from now on."""
    ask("DELETE", f"/rest/searches?slug=eq.{quote(slug)}", server=True)
    ask("POST", "/rest/searches", {"slug": slug, "owner_id": user}, server=True)
    with LOCK:
        SEEN.clear()


def new_slug(user, name):
    """A folder of their own. The random end keeps two people called Alex apart and says nothing to anybody who guesses."""
    slug = f"{re.sub(r'[^a-z0-9]+', '-', str(name).lower()).strip('-')[:20].strip('-') or 'me'}-{secrets.token_hex(5)}"
    ask("POST", "/rest/searches", {"slug": slug, "owner_id": user}, server=True)
    forget(user=user)
    return slug


# ---------- how much each person may search ----------


def left(user):
    most = limits()
    return {k: call("radar_left", p_owner=user, p_kind=k, p_of=most[k]) for k in KINDS}


def _allowed(got, kind):
    """What the database answered, or the reason why not in the person's words."""
    if got.get("limit") == "person":
        opens = got["left"]["next"]
        when = time.strftime("%A %d %B", time.localtime(opens)).replace(" 0", " ") if opens else ""
        raise Limit(f"You've used your {got['left']['of']} {KINDS[kind]} for this week." + (f" The next one opens on {when}." if when else ""))
    if got.get("limit") == "paused":
        raise Limit("New searches are paused for now. Your results are still here.")
    if got.get("limit") == "busy":
        raise AccountError("Something else is running. Try again when it finishes.")
    if got.get("limit") == "all":
        raise Limit("Job radar has reached its searches for today. Try again tomorrow: yours is still there.")
    if got.get("limit"):
        raise AccountError("These results don't belong to any account.")
    return got["use"]


def may(user, *kinds):
    """Raises Limit when one of these can't be started now. Takes nothing."""
    for k in kinds:
        most = limits()
        _allowed(call("radar_spend", p_owner=user, p_slug=None, p_kind=k, p_of=most[k], p_all=most["all"], p_take=False), k)


# ---------- what is running ----------


def begin(slug, kind):
    """Take one from the person these results belong to and mark it as waiting to start. Returns its number."""
    most = limits()
    return _allowed(call("radar_begin", p_slug=slug, p_kind=kind, p_of=most.get(kind, 0), p_all=most["all"]), kind)


def claim(use):
    """False when another copy has already started this one: AWS may deliver the same request twice."""
    return bool(ask("PATCH", f"/rest/usage?id=eq.{int(use)}&state=eq.queued&select=id", {"state": "running", "beat": stamp()}, server=True)[0])


def beat(use, lines):
    """It is still going, and this far."""
    ask("PATCH", f"/rest/usage?id=eq.{int(use)}&state=in.(queued,running)", {"state": "running", "beat": stamp(), "lines": lines}, server=True)


def end(use, ok, lines=(), error=None, usd=0, credits=0):
    """It finished. When it didn't work out, the person gets it back."""
    row = {"state": "done" if ok else "failed", "failed": not ok, "finished": stamp(), "beat": stamp(), "error": (error or "")[:300] or None}
    ask("PATCH", f"/rest/usage?id=eq.{int(use)}", {**row, "lines": list(lines), "usd": round(usd, 5), "credits": credits}, server=True)


def jobs(slug):
    """The last things started for this person, newest first."""
    return ask("GET", f"/rest/usage?slug=eq.{quote(slug)}&order=id.desc&limit=10", server=True)[0]


def going(row):
    return row["state"] in ("queued", "running") and time.time() - seconds(row["beat"]) < 180


def seconds(when):
    """A time from the database, as seconds. Python before 3.11 needs all six decimals and no Z."""
    when = re.sub(r"\.(\d+)", lambda m: "." + m[1][:6].ljust(6, "0"), str(when).replace("Z", "+00:00"))
    return datetime.fromisoformat(re.sub(r"([+-]\d\d)$", r"\1:00", when)).timestamp()


def events(user, kinds):
    """What a person did, for the admin page: that they opened a job or applied, never which one."""
    if kinds:
        ask("POST", "/rest/events", [{"owner_id": user, "kind": k} for k in kinds], server=True)


# ---------- for whoever runs the app ----------


def users(email=""):
    out = []
    while True:
        got = ask(
            "GET",
            f"/auth/admin/list-users?limit=100&offset={len(out)}&sortBy=email" + (f"&searchField=email&searchValue={quote(email)}" if email else ""),
            server=True,
        )[0]
        out += got["users"]
        if not got["users"] or len(out) >= got.get("total", 0):
            return out


def people():
    """Everyone with an account and what they have left, for `python -m radar accounts`."""
    slugs: dict = {}
    for r in ask("GET", "/rest/searches?select=slug,owner_id&order=slug", server=True)[0]:
        slugs.setdefault(r["owner_id"], []).append(r["slug"])
    return [{"id": u["id"], "email": u["email"], "slugs": slugs.get(u["id"], []), "left": left(u["id"])} for u in users()]


def id_of(email):
    email = clean_email(email)
    found = next((u["id"] for u in users(email) if u["email"] == email), None)
    if not found:
        raise AccountError("Nobody has an account with that email.")
    return found
