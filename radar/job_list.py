"""The list of open jobs every search looks in, copied once a day to shared/jobs/ (about 170 MB) and then read from disk.

What it is: the title, employer, place, date and pay of every job on employers' own hiring systems and on EURES, the EU's job
portal. Dataset by Stapply, CC0:
https://github.com/kalil0321/ats-scrapers. One copy serves every search and every person, so a search starts at once, "find
more" costs nothing, and what someone searches for never leaves this machine.
A source that can't be reached keeps its last copy for up to a week.
"""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "shared" / "jobs"
BASE = "https://storage.stapply.ai/jobs/v1/{}/jobs.parquet"
# Hiring systems and employers' own sites whose ads can be read. Left out on purpose: job boards (they have their own terms) and
# public employment services (each country has its own rules for reuse). The exception is EURES: its legal notice allows reuse when
# the European Labour Authority is named as the source, which the results page and the landing page do.
# These hold the ad's text in the dataset, and it is read from there (radar/list_text.py)
FROM_LIST = [
    "workday",
    "eures",
    "bizneo",
    "manatal",
    "paylocity",
    "apploi",
    "ukg",
    "paycom",
    "dayforce",
    "adp",
    "clearcompany",
    "careerplug",
    "applitrack",
    "talentsoft",
    "paradox",
    "avature",
    "paycor",
    "taleo_enterprise",
    "applicantpro",
    "isolved_hire",
    "zoho_recruit",
    "cornerstone",
    "coveto",
    "amazon",
    "hireology",
    "hiringthing",
    "brassring",
    "pageup",
    "betterteam",
    "varbi",
    "tesla",
    "recruiterflow",
    "crelate",
    "catsone",
    "peopleadmin",
    "comeet",
    "applicantstack",
    "emply",
    "tiktok",
    "easycruit",
    "reachmee",
    "gusto",
    "apple",
    "google",
    "meta",
    "bytedance",
    "onapply",
    "hiretrue",
    "gem",
    "gr8people",
    "traffit",
    "jobscore",
]
SOURCES = [
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "personio",
    "teamtailor",
    "recruitee",
    "workable",
    "phenom",
    "eightfold",
    "softgarden",
    "join_com",
    "jazzhr",
    "talentbrew",
    "career_site",
    "bamboohr",
    "rippling",
    "breezy",
    "pinpoint",
    "rexx",
    "homerun",
    "jobvite",
    "concludis",
    "dvinci",
    "jobtoolz",
    "bite",
    "taleo",
    "recruiterbox",
    "uber",
    "oracle",
    "successfactors",
    *FROM_LIST,
]  # the biggest last
COLUMNS = "url, title, company, location, country_iso, is_remote, posted_at, salary_min, salary_max, salary_currency, salary_period, employment_type"
# What to keep of a source, when it isn't everything: EURES has ads that hide the employer, which can't be looked into, and the
# same ad several times.
ONLY = {
    "eures": "AND trim(coalesce(company, '')) <> '' "
    "QUALIFY row_number() OVER (PARTITION BY lower(title), lower(company), location ORDER BY posted_at DESC, url) = 1"
}
KEEP_DAYS = 60  # older ads are mostly forgotten ones; the ones without a date are kept, their page says if they are still open
FRESH = 20 * 3600  # seconds before a copy is replaced
STALE = 7 * 86400  # seconds before a copy that couldn't be replaced is no longer used


def path_of(source):
    return FOLDER / f"{source}.parquet"


def age(source):
    try:
        return time.time() - path_of(source).stat().st_mtime
    except OSError:
        return float("inf")


def files():
    return [path_of(s) for s in SOURCES if age(s) < STALE]


def connect():
    import duckdb

    c = duckdb.connect()
    c.execute("INSTALL httpfs; LOAD httpfs; SET threads=2")
    return c


def copy(source, deadline):
    """Replace one source's copy. Written beside it first, so a dropped connection never leaves half a list."""
    tmp = FOLDER / f"{source}.{os.getpid()}.tmp"
    c = connect()
    stop = threading.Timer(max(1, deadline - time.time()), c.interrupt)
    stop.start()
    try:
        c.execute(f"""COPY (SELECT {COLUMNS} FROM '{BASE.format(source)}'
                            WHERE (posted_at IS NULL OR posted_at >= CAST(current_date - {KEEP_DAYS} AS VARCHAR)) {ONLY.get(source, "")})
                      TO '{tmp.as_posix()}' (FORMAT parquet, COMPRESSION zstd)""")
        os.replace(tmp, path_of(source))
    finally:
        stop.cancel()
        c.close()
        tmp.unlink(missing_ok=True)


def copy_again(source, deadline):
    """copy(), with a second try if the connection dropped and there is still time."""
    try:
        return copy(source, deadline)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "InterruptException" or deadline - time.time() < 5:
            raise
        time.sleep(1)
        return copy(source, deadline)


def refresh(deadline):
    """Bring every copy up to date. Returns what couldn't be; those keep their last copy, if there is one."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    errors = []

    def one(source):
        if age(source) < FRESH:
            return
        try:
            copy_again(source, deadline)
        except Exception as e:  # noqa: BLE001  one broken source must not lose the others
            errors.append(f"{source}: {type(e).__name__}" + ("" if age(source) < STALE else ", left out"))

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(one, SOURCES))
    return errors
