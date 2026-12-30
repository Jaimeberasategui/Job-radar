"""Accounts for when several people use the same app: who is signed in, whose results are whose, and how much each may search.

Off by default. `python -m radar app --accounts` (or RADAR_ACCOUNTS=1 in .env) turns it on. People join with an invitation
(`python -m radar invite`), because every search costs the person who runs the app real money.

Everything is in one small database, private/accounts.db, which never goes to GitHub. Passwords are kept as scrypt hashes;
sessions, invitations and reset links only as SHA-256 of a random code, so a copy of the database opens nobody's account.
"""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DB = Path(os.environ.get("RADAR_ACCOUNTS_DB") or Path(__file__).resolve().parent.parent / "private" / "accounts.db")
DAY = 86400
WEEK = 7 * DAY
SESSION = 30 * DAY
RESET = DAY
INVITE = 14 * DAY
SCRYPT = {"n": 2**15, "r": 8, "p": 3, "maxmem": 64 * 1024 * 1024}
KINDS = {"run": "searches", "init": "CV readings", "add": "added jobs"}
TABLES = """
create table if not exists users (id integer primary key, email text not null unique, name text not null, password blob not null, salt blob not null, created real not null);
create table if not exists sessions (code text primary key, user integer not null references users on delete cascade, expires real not null);
create table if not exists links (code text primary key, kind text not null, user integer references users on delete cascade, expires real not null, used real);
create table if not exists searches (slug text primary key, user integer not null references users on delete cascade);
create table if not exists usage (id integer primary key, user integer references users on delete set null, kind text not null, at real not null, failed integer not null default 0);
create table if not exists tries (who text not null, at real not null);
"""


class AccountError(ValueError):
    """Something the person can put right. The message is written for them."""


class Limit(AccountError):
    """They have used what they may use for now."""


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


@contextmanager
def db():
    """One change at a time: `begin immediate` means two requests can't both take the last search."""
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=15, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute("pragma foreign_keys=on")
        c.executescript(TABLES)
        c.execute("begin immediate")
        yield c
        c.execute("commit")
    except BaseException:
        if c.in_transaction:
            c.execute("rollback")
        raise
    finally:
        c.close()


def sha(code):
    return hashlib.sha256(str(code).encode()).hexdigest()


def hashed(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)


def clean_email(email):
    email = str(email or "").strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s.]+", email):
        raise AccountError("Enter your email address, such as alex@example.com.")
    return email


def clean_password(password):
    if not isinstance(password, str) or not 10 <= len(password) <= 200:
        raise AccountError("Choose a password of at least 10 characters.")
    return password


# ---------- links: invitations and new passwords ----------


def new_link(kind, user=None, lasts=INVITE):
    code = secrets.token_urlsafe(24)
    with db() as c:
        c.execute("insert into links values (?,?,?,?,null)", (sha(code), kind, user, time.time() + lasts))
    return code


def reset_link(email):
    """A code that lets this person choose a new password, once, within a day."""
    with db() as c:
        u = c.execute("select id from users where email=?", (clean_email(email),)).fetchone()
    if not u:
        raise AccountError("Nobody has an account with that email.")
    return new_link("reset", u["id"], RESET)


def use_link(c, code, kind):
    """Marks the link as used and returns it. Works once."""
    now = time.time()
    if c.execute("update links set used=? where code=? and kind=? and used is null and expires>?", (now, sha(code), kind, now)).rowcount != 1:
        raise AccountError(
            "This invitation has been used or has expired. Ask for a new one."
            if kind == "invite"
            else "This link has been used or has expired. Ask for a new one."
        )
    return c.execute("select * from links where code=?", (sha(code),)).fetchone()


# ---------- signing in and out ----------


def new_session(c, user):
    code = secrets.token_urlsafe(32)
    c.execute("delete from sessions where expires<?", (time.time(),))
    c.execute("insert into sessions values (?,?,?)", (sha(code), user, time.time() + SESSION))
    return code


def sign_up(email, name, password, invite):
    email, password = clean_email(email), clean_password(password)
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise AccountError("Enter your name.")
    salt = secrets.token_bytes(16)
    with db() as c:
        use_link(c, invite, "invite")  # undone with everything else if the account can't be made
        if c.execute("select 1 from users where email=?", (email,)).fetchone():
            raise AccountError("There is already an account with that email. Sign in instead.")
        u = c.execute("insert into users (email,name,password,salt,created) values (?,?,?,?,?)", (email, name, hashed(password, salt), salt, time.time()))
        return new_session(c, u.lastrowid)


def too_many(c, *who):
    """Slows down guessing: 10 wrong passwords for an email, or 50 from one address, in 15 minutes."""
    c.execute("delete from tries where at<?", (time.time() - 900,))
    for w, most in zip(who, (10, 50)):
        if c.execute("select count(*) from tries where who=?", (w,)).fetchone()[0] >= most:
            raise AccountError("Too many attempts. Wait 15 minutes and try again.")


def sign_in(email, password, address=""):
    email, password = clean_email(email), str(password or "")[:200]
    who = ("e:" + email, "a:" + address)
    with db() as c:
        too_many(c, *who)
        c.executemany("insert into tries values (?,?)", [(w, time.time()) for w in who])  # taken back below when it's right
        u = c.execute("select * from users where email=?", (email,)).fetchone()
    # an unknown email takes as long as a wrong password, so the answer doesn't tell who has an account
    right = hmac.compare_digest(hashed(password, u["salt"] if u else b"0" * 16), u["password"] if u else b"0" * 64)
    if not u or not right:
        raise AccountError("That email and password don't match.")
    with db() as c:
        c.execute("delete from tries where who=?", (who[0],))
        c.execute("delete from tries where rowid=(select max(rowid) from tries where who=?)", (who[1],))
        return new_session(c, u["id"])


def who(code):
    """The person this session belongs to: {id, email, name}, or None."""
    if not code:
        return None
    with db() as c:
        u = c.execute(
            "select u.id, u.email, u.name from sessions s join users u on u.id=s.user where s.code=? and s.expires>?", (sha(code), time.time())
        ).fetchone()
    return dict(u) if u else None


def sign_out(code):
    with db() as c:
        c.execute("delete from sessions where code=?", (sha(code),))


def set_password(c, user, password):
    """Every other device has to sign in again."""
    salt = secrets.token_bytes(16)
    c.execute("update users set password=?, salt=? where id=?", (hashed(password, salt), salt, user))
    c.execute("delete from sessions where user=?", (user,))


def check_password(c, user, password):
    u = c.execute("select password, salt from users where id=?", (user,)).fetchone()
    if not u or not hmac.compare_digest(hashed(str(password or "")[:200], u["salt"]), u["password"]):
        raise AccountError("That isn't your current password.")


def change_password(user, old, new):
    with db() as c:
        check_password(c, user, old)
        set_password(c, user, clean_password(new))
        return new_session(c, user)


def reset_password(code, new):
    new = clean_password(new)
    with db() as c:
        user = use_link(c, code, "reset")["user"]
        set_password(c, user, new)
        return new_session(c, user)


def delete(user, password, erase):
    """Close the account. `erase(slugs)` removes the person's files first: if that fails, nothing here changes."""
    with db() as c:
        check_password(c, user, password)
        erase([r["slug"] for r in c.execute("select slug from searches where user=?", (user,))])
        c.execute("delete from users where id=?", (user,))


# ---------- whose results are whose ----------


def give(slug, user):
    with db() as c:
        c.execute("insert into searches values (?,?) on conflict (slug) do update set user=excluded.user", (slug, user))


def slugs(user):
    with db() as c:
        return [r["slug"] for r in c.execute("select slug from searches where user=? order by slug", (user,))]


def owns(user, slug):
    with db() as c:
        return bool(c.execute("select 1 from searches where slug=? and user=?", (slug, user)).fetchone())


def new_slug(user, name):
    """A folder of their own. The random end keeps two people called Alex apart and says nothing to anybody who guesses."""
    slug = f"{re.sub(r'[^a-z0-9]+', '-', str(name).lower()).strip('-')[:20].strip('-') or 'me'}-{secrets.token_hex(5)}"
    give(slug, user)
    return slug


# ---------- how much each person may search ----------


def _left(c, user, kind):
    most, since = limits()[kind], time.time() - WEEK
    rows = [r["at"] for r in c.execute("select at from usage where user=? and kind=? and at>? and failed=0 order by at", (user, kind, since))]
    tried = c.execute("select count(*) from usage where user=? and kind=? and at>?", (user, kind, since)).fetchone()[0]
    left = max(0, most - len(rows))
    if tried >= most * 2 + 2:  # failed ones are given back, but not without end: they cost money too
        left = 0
        rows = rows or [r["at"] for r in c.execute("select at from usage where user=? and kind=? and at>? order by at", (user, kind, since))]
    return {"left": left, "of": most, "next": rows[0] + WEEK if not left and rows else None}


def left(user):
    with db() as c:
        return {k: _left(c, user, k) for k in KINDS}


def _may(c, user, kind):
    got = _left(c, user, kind)
    if not got["left"]:
        when = time.strftime("%A %d %B", time.localtime(got["next"])).replace(" 0", " ") if got["next"] else ""
        raise Limit(f"You've used your {got['of']} {KINDS[kind]} for this week." + (f" The next one opens on {when}." if when else ""))
    if kind == "run":
        today = c.execute("select count(*) from usage where kind='run' and at>?", (time.time() - DAY,)).fetchone()[0]
        if today >= limits()["all"]:
            raise Limit("Job radar has reached its searches for today. Try again tomorrow: yours is still there.")


def may(user, *kinds):
    """Raises Limit when one of these can't be started now. Takes nothing."""
    with db() as c:
        for k in kinds:
            _may(c, user, k)


def spend(slug, kind):
    """Take one from the person these results belong to. Returns what `failed` needs to give it back."""
    with db() as c:
        s = c.execute("select user from searches where slug=?", (slug,)).fetchone()
        if not s:
            raise AccountError("These results don't belong to any account.")
        _may(c, s["user"], kind)
        return c.execute("insert into usage (user,kind,at) values (?,?,?)", (s["user"], kind, time.time())).lastrowid


def failed(use):
    """It didn't work out: the person gets it back."""
    with db() as c:
        c.execute("update usage set failed=1 where id=?", (use,))


def people():
    """Everyone with an account and what they used in 7 days, for `python -m radar accounts`."""
    with db() as c:
        users = [dict(u) for u in c.execute("select id, email, name, created from users order by created")]
    return [{**u, "slugs": slugs(u["id"]), "left": left(u["id"])} for u in users]


def id_of(email):
    with db() as c:
        u = c.execute("select id from users where email=?", (clean_email(email),)).fetchone()
    if not u:
        raise AccountError("Nobody has an account with that email.")
    return u["id"]
