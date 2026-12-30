"""Keeps each person's folder (CV, answers, results) in a private S3 bucket, for a server whose own disk doesn't last.

Off unless RADAR_BUCKET names a bucket: on your own computer people/ is all there is. The search still works on files on disk. This
copies a folder to the bucket after every change, and back when a server that doesn't have it is asked for it. Nobody gets an address
of a file in the bucket: everything goes through radar/app.py, which has already checked whose it is.
"""

import hashlib
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

LOCKS: dict = {}
LOCK = threading.Lock()


def bucket():
    return os.environ.get("RADAR_BUCKET", "")


def s3():
    import boto3

    return boto3.client("s3")


def lock(slug):
    with LOCK:
        return LOCKS.setdefault(slug, threading.RLock())


def there(client, slug):
    """{path within the folder: ETag} of what the bucket has."""
    out, start = {}, f"people/{slug}/"
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket(), Prefix=start):
        out.update({o["Key"][len(start) :]: o["ETag"].strip('"') for o in page.get("Contents", [])})
    return out


def drop(client, slug, paths):
    for i in range(0, len(paths), 1000):
        got = client.delete_objects(Bucket=bucket(), Delete={"Objects": [{"Key": f"people/{slug}/{p}"} for p in paths[i : i + 1000]], "Quiet": True})
        if got.get("Errors"):
            raise OSError(f"{len(got['Errors'])} files could not be deleted")


def save(people, slug):
    """Make the bucket's copy the same as the folder."""
    with lock(slug):
        d = Path(people) / slug
        if not (d / "cv.pdf").exists():  # never take an empty folder for the truth
            return
        client = s3()
        had = there(client, slug)
        here = {p.relative_to(d).as_posix(): p for p in d.rglob("*") if p.is_file()}
        for name, p in here.items():
            data = p.read_bytes()
            if had.get(name) != hashlib.md5(data, usedforsecurity=False).hexdigest():
                client.put_object(Bucket=bucket(), Key=f"people/{slug}/{name}", Body=data)
        drop(client, slug, [n for n in had if n not in here])


def changed(people, slug):
    """Save in the background. If it fails, the next change tries again."""

    def go():
        try:
            save(people, slug)
        except Exception as e:
            print(f"  couldn't copy {slug} to the bucket: {type(e).__name__}", file=sys.stderr)

    if bucket():
        threading.Thread(target=go, daemon=True).start()


def fetch(people, slug):
    """Bring the folder back if this server doesn't have it. All of it or nothing, so half a folder is never saved over the whole one."""
    d = Path(people) / slug
    if not bucket() or d.exists():
        return
    with lock(slug):
        if d.exists():
            return
        client = s3()
        names = there(client, slug)
        if "cv.pdf" not in names:
            return
        tmp = Path(tempfile.mkdtemp(prefix="_fetch-", dir=people))
        try:
            for name in names:
                p = (tmp / name).resolve()
                if tmp.resolve() not in p.parents:
                    raise OSError("a file outside the folder")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(client.get_object(Bucket=bucket(), Key=f"people/{slug}/{name}")["Body"].read())
            tmp.rename(d)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def erase(slug):
    """Raises if anything is left, so nobody is told that their CV is gone when it isn't."""
    if bucket():
        with lock(slug):
            client = s3()
            drop(client, slug, list(there(client, slug)))
            if there(client, slug):
                raise OSError("files are still in the bucket")
