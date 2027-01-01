"""Job radar on AWS Lambda: the same app, in two functions made from one image (Dockerfile).

  web    answers the pages. Each copy runs radar/app.py's server inside itself and passes it one request at a time.
  work   does one search, CV reading or added job from start to end, away from the pages. app.hand_over() asks for it.
         A schedule also calls it once a day with {"refresh": true}, to copy the list of open jobs.

A copy's disk is only a place to work: people's folders and what searches share live in S3 (radar/files.py), and what is running
lives in the database (radar/accounts.py). Only /tmp can be written to, so in the image people/ and shared/ are links to there.
"""

import base64
import gzip
import hmac
import http.client
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
TMP = Path("/tmp")  # noqa: S108  the only place Lambda lets us write
TEXT = ("text/", "application/json", "application/javascript", "image/svg")
BIGGEST = 5_900_000  # Lambda refuses an answer over 6 MB
READY: dict = {}


def secrets():
    """The Claude and Firecrawl keys and the door's password, from AWS Systems Manager. They are never in the image or the template."""
    path = os.environ.get("RADAR_SECRETS")
    if not path:
        return
    import boto3

    for page in boto3.client("ssm").get_paginator("get_parameters_by_path").paginate(Path=path, WithDecryption=True):
        for p in page["Parameters"]:
            os.environ[p["Name"].rsplit("/", 1)[-1]] = p["Value"]


def prepare():
    """Once for each copy of the function."""
    if READY.get("app"):
        return READY["app"]
    os.environ |= {"HOME": str(TMP), "RADAR_ACCOUNTS": "1", "RADAR_HTTPS": "1"}
    secrets()
    shutil.rmtree(TMP / "people", ignore_errors=True)
    (TMP / "people").mkdir()
    shutil.copytree(ROOT / "shared-start", TMP / "shared", dirs_exist_ok=True, copy_function=shutil.copy)  # cities, maps...
    if not (TMP / ".duckdb").exists():  # its extension is used from the image, so nothing has to be run from /tmp
        (TMP / ".duckdb").symlink_to(ROOT / "home-start" / ".duckdb")
    from . import app

    READY["app"] = app
    return app


def port():
    if not READY.get("port"):
        app = prepare()
        srv = app.http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        READY["port"] = srv.server_port
    return READY["port"]


def web(event, _=None):
    """One request, as a Lambda function URL sends it. Only Amplify's side of the site knows the door's password, so nobody can come in
    by the function's own address and say they are somebody else."""
    app = prepare()
    sent = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    door = os.environ.get("RADAR_DOOR", "")
    if not door or not hmac.compare_digest(sent.get("x-radar-door", "").encode(), door.encode()):
        return {"statusCode": 403, "body": "Forbidden"}
    ask = event["requestContext"]["http"]
    body = event.get("body") or ""
    body = base64.b64decode(body) if event.get("isBase64Encoded") else body.encode()
    headers = {k: sent[k] for k in ("content-type", "origin", "if-modified-since", "accept") if k in sent}
    headers |= {"Host": urlparse(os.environ["RADAR_URL"]).netloc, "Cookie": "; ".join(event.get("cookies") or []), "Content-Length": str(len(body))}
    headers["X-Radar-Address"] = sent.get("x-radar-address", "")
    c = http.client.HTTPConnection("127.0.0.1", port(), timeout=58)
    try:
        path = event.get("rawPath") or "/"
        c.request(ask["method"], path + (f"?{event['rawQueryString']}" if event.get("rawQueryString") else ""), body or None, headers)
        r = c.getresponse()
        data = r.read()
    finally:
        c.close()
    app.files.tidy(app.PEOPLE)
    out = {k.lower(): v for k, v in r.getheaders() if k.lower() not in ("set-cookie", "content-length", "connection", "server", "date", "transfer-encoding")}
    if out.get("content-type", "").startswith(TEXT) and len(data) > 1000 and "gzip" in sent.get("accept-encoding", ""):
        data, out["content-encoding"] = gzip.compress(data, 5), "gzip"
    if len(data) * 4 / 3 > BIGGEST:
        print(f"answer too big: {path} {len(data):,} bytes", file=sys.stderr)
        return {"statusCode": 507, "headers": {"content-type": "application/json"}, "body": '{"error": "That file is too big to show here."}'}
    return {
        "statusCode": r.status,
        "headers": out,
        "cookies": r.msg.get_all("Set-Cookie") or [],
        "body": base64.b64encode(data).decode(),
        "isBase64Encoded": True,
    }


def work(event, context=None):
    app = prepare()
    shared = ROOT / "shared"
    app.files.fetch_shared(shared)
    if event.get("refresh"):
        from . import job_list

        left = context.get_remaining_time_in_millis() / 1000 if context else 600
        wrong = job_list.refresh(time.time() + left - 60)
        app.files.save_shared(shared)
        print(f"job lists copied, {len(wrong)} missing", *wrong, sep="\n  ")
        return
    try:
        app.work(event)
        app.files.save_shared(shared)
    finally:
        shutil.rmtree(app.PEOPLE / event["slug"], ignore_errors=True)  # nobody's CV waits on this disk for the next person's search
        app.files.BASE.pop(event["slug"], None)
        app.JOBS.pop(event["slug"], None)
