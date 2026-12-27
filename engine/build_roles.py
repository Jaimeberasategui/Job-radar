"""Rebuild shared/roles.tsv, the job titles offered while someone types a role: titles that at least 12 employers use right
now, in any language, the most used first. Needs the daily list of open jobs (radar/job_list.py).

  python engine/build_roles.py"""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from radar import job_list  # noqa: E402

LEVEL = (
    r"\d|\b(senior|sr|junior|jr|lead|head|principal|staff|intern|internship|praktikum|werkstudent|stage|remote|part.time|full.time|"
    r"teilzeit|vollzeit|m/w|urgent|hiring|ii|iii|iv)\b"
)
VAGUE = (
    "manager",
    "director",
    "associate",
    "assistant",
    "specialist",
    "analyst",
    "engineer",
    "supervisor",
    "vice president",
    "mitarbeiter",
    "initiativbewerbung",
    "associate director",
    "consultant",
    "coordinator",
    "advisor",
    "officer",
    "team leader",
    "technician",
    "worker",
    "talent community",
    "general application",
    "spontaneous application",
    "open application",
    "candidature spontanee",
    "other",
)
rows = (
    duckdb.connect()
    .execute(
        r"""
    WITH x AS (SELECT trim(regexp_replace(regexp_replace(title, '\s*[\(\[|/–—:,].*$', ''), '\s+-\s.*$', '')) AS t, lower(company) AS co
               FROM read_parquet($1)),
         y AS (SELECT lower(t) AS k, mode(t) AS t, count(DISTINCT co) AS n FROM x
               WHERE length(t) BETWEEN 4 AND 42 AND NOT regexp_matches(lower(t), $2) GROUP BY 1)
    SELECT t, n FROM y WHERE n >= 12 AND NOT list_contains($3, strip_accents(k)) ORDER BY n DESC, t""",
        [[p.as_posix() for p in job_list.files()], LEVEL, list(VAGUE)],
    )
    .fetchall()
)
(job_list.ROOT / "shared" / "roles.tsv").write_text(
    "# Job titles at least 12 employers use, the most used first. From the Stapply dataset (CC0). Built by engine/build_roles.py\n"
    + "\n".join(t.replace("\t", " ") for t, _ in rows)
    + "\n",
    encoding="utf-8",
)
print(len(rows), "titles")
