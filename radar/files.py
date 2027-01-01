"""Keeps each person's folder (CV, answers, results) in a private S3 bucket, for servers whose own disk doesn't last.

Off unless RADAR_BUCKET names a bucket: on your own computer people/ is all there is. The search still works on files on disk.

Several copies of the app can be serving the same person, so the bucket is what counts:
  fetch  before a request: bring what changed since this copy last looked
  save   after a change, before the person gets their answer: send only what changed here. If somebody else changed the same file in
         the meantime it raises Changed and nothing of theirs is lost: fetch and do it again.
Nobody gets an address of a file in the bucket: everything goes through radar/app.py, which has already checked whose it is.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LOCKS: dict = {}
LOCK = threading.Lock()
BASE: dict = {}  # slug -> {file: (its ETag in the bucket, what it looked like on disk then)}
# big, and seldom needed by a page: brought only when somebody asks for that file, or for everything
LATER = re.compile(r"^(output/|data/cv_history/|site/(cv|logos|geo|vendor)/|past/[^/]+/(cv|cvs|logos)/)")


class Changed(Exception):
    """The bucket has a newer copy of a file that was changed here too."""


def bucket():
    return os.environ.get("RADAR_BUCKET", "")


def s3():
    import boto3
    from botocore.config import Config

    return boto3.client("s3", config=Config(max_pool_connections=32))


def lock(slug):
    with LOCK:
        return LOCKS.setdefault(slug, threading.RLock())


def listed(client, start):
    """{path after `start`: (ETag, when it was saved)} of what the bucket has."""
    out = {}
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket(), Prefix=start):
        out.update({o["Key"][len(start) :]: (o["ETag"].strip('"'), o["LastModified"].timestamp()) for o in page.get("Contents", [])})
    return out


def look(p):
    s = p.stat()
    return s.st_mtime_ns, s.st_size


def md5(data):
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def conflict(e):
    return str(getattr(e, "response", {}).get("Error", {}).get("Code")) in ("PreconditionFailed", "ConditionalRequestConflict", "412", "409")


def bring(client, start, names, to, when):
    """Copy these files here. All of them arrive before the first one is put in its place."""
    to = to.resolve()  # people/ and shared/ can be links to a disk that can be written to
    to.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="_fetch-", dir=to.parent))
    try:

        def one(name):
            if ".." in name.split("/") or name.startswith("/") or "\\" in name or ":" in name:
                raise OSError("a file outside the folder")
            p = tmp / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(client.get_object(Bucket=bucket(), Key=start + name)["Body"].read())
            os.utime(p, (when[name][1], when[name][1]))  # pages show when a CV was uploaded

        with ThreadPoolExecutor(16) as pool:
            list(pool.map(one, names))
        for name in names:
            (to / name).parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp / name, to / name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def fetch(people, slug, want=""):
    """Make this copy's folder as new as the bucket's. `want`: one more file that is needed, or "*" for every file."""
    if not bucket():
        return
    d = Path(people) / slug
    with lock(slug):
        client, start = s3(), f"people/{slug}/"
        there = listed(client, start)
        if "cv.pdf" not in there:  # somebody new, not saved yet
            return
        if not d.exists():
            BASE.pop(slug, None)
        base = BASE[slug] = BASE.pop(slug, {})  # the last one used goes last, for tidy()
        need = []
        for name, (tag, _) in there.items():
            if name in base:
                if base[name][0] != tag:
                    need.append(name)
            elif (d / name).exists():  # from before this program started: adopted if it is the same, else kept and saved later
                if md5((d / name).read_bytes()) == tag:
                    base[name] = (tag, look(d / name))
            elif want in ("*", name) or not LATER.match(name):
                need.append(name)
        if need:
            bring(client, start, need, d, there)
        base.update({n: (there[n][0], look(d / n)) for n in need})
        for name in [n for n in base if n not in there]:
            (d / name).unlink(missing_ok=True)
            del base[name]


def save(people, slug):
    """Send what changed in this copy's folder. Raises Changed when the bucket's copy of one of those files is newer."""
    if not bucket():
        return
    d = Path(people) / slug
    with lock(slug):
        if not (d / "cv.pdf").exists():  # never take an empty folder for the truth
            return
        client, start = s3(), f"people/{slug}/"
        if slug not in BASE:
            fetch(people, slug)  # what is already there isn't sent again
        base = BASE.setdefault(slug, {})
        here = {p.relative_to(d).as_posix(): p for p in d.rglob("*") if p.is_file()}

        def send(name):
            p, had = here[name], base.get(name)
            now = look(p)
            if had and had[1] == now:
                return
            data = p.read_bytes()
            if had and had[0] == md5(data):
                base[name] = (had[0], now)
                return
            try:
                r = client.put_object(Bucket=bucket(), Key=start + name, Body=data, **({"IfMatch": had[0]} if had else {}))
            except Exception as e:
                raise Changed(name) if conflict(e) else e from None
            base[name] = (r["ETag"].strip('"'), now)

        first = [n for n in here if n.endswith("app_state.json")]  # the file two copies are most likely to change: ask about it first
        for name in first:
            send(name)
        with ThreadPoolExecutor(16) as pool:
            list(pool.map(send, [n for n in here if n not in first]))
        gone = [n for n in base if n not in here]
        drop(client, start, gone)
        for n in gone:
            del base[n]


def drop(client, start, names):
    for i in range(0, len(names), 1000):
        got = client.delete_objects(Bucket=bucket(), Delete={"Objects": [{"Key": start + n} for n in names[i : i + 1000]], "Quiet": True})
        if got.get("Errors"):
            raise OSError(f"{len(got['Errors'])} files could not be deleted")


def erase(slug):
    """Raises if anything is left, so nobody is told that their CV is gone when it isn't."""
    if bucket():
        with lock(slug):
            client, start = s3(), f"people/{slug}/"
            drop(client, start, list(listed(client, start)))
            if listed(client, start):
                raise OSError("files are still in the bucket")
            BASE.pop(slug, None)


def tidy(people, keep=6):
    """Drop this copy's oldest folders, so its small disk doesn't fill up. The bucket still has them."""
    for slug in list(BASE)[:-keep]:
        with lock(slug):
            shutil.rmtree(Path(people) / slug, ignore_errors=True)
            BASE.pop(slug, None)


# ---------- what every search shares: the daily job list, and what is known about employers ----------

LEARNT = ("companies.json", "growth.json", "addresses.json")


def fetch_shared(shared):
    client, start = s3(), "shared/"
    there = listed(client, start)
    new = [n for n, (_, when) in there.items() if not (shared / n).exists() or (shared / n).stat().st_mtime < when - 1 or n in LEARNT]
    bring(client, start, new, shared, there)


def save_shared(shared):
    """Employers looked up here are added to the ones the others looked up. Job lists copied here replace older ones."""
    client, start = s3(), "shared/"
    there = listed(client, start)
    for p in (shared / "jobs").glob("*.parquet"):
        name = f"jobs/{p.name}"
        if name not in there or p.stat().st_mtime > there[name][1] + 1:
            with open(p, "rb") as f:
                client.put_object(Bucket=bucket(), Key=start + name, Body=f)
    for name in LEARNT:
        if (shared / name).exists():
            learn(client, start + name, json.loads((shared / name).read_text(encoding="utf-8")))


def learn(client, key, mine):
    for _ in range(5):
        try:
            got = client.get_object(Bucket=bucket(), Key=key)
            old, how = json.loads(got["Body"].read()), {"IfMatch": got["ETag"]}
        except Exception as e:
            if str(getattr(e, "response", {}).get("Error", {}).get("Code")) not in ("NoSuchKey", "404"):
                raise
            old, how = {}, {"IfNoneMatch": "*"}
        both = {**old, **mine}
        if both == old:
            return
        try:
            client.put_object(Bucket=bucket(), Key=key, Body=json.dumps(both, ensure_ascii=False, indent=1).encode(), **how)
            return
        except Exception as e:
            if not conflict(e):
                raise
