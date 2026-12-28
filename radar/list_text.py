"""Ad texts that come from the daily dataset itself instead of the ad's own page.

EURES (the EU's job portal) asks robots to wait ten seconds between pages, and Workday soon answers "too many
requests", and many hiring systems don't write the text in their pages. The dataset has it. It is one big file per source, cut into blocks (often 8 MB of text), and a block is the least that
can be downloaded. So plan() finds which blocks hold a search's ads, takes the best ones that fit in BUDGET and marks the rest
as "far": they wait until the person asks for more, when plan() chooses again.
"""

import bisect
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from . import job_list

SOURCES = set(job_list.FROM_LIST)
BUDGET = 130  # MB of text downloaded per search, all sources together
LOOKUP = 25  # seconds to find where the ads are


def _file(source):
    return f"read_parquet('{job_list.BASE.format(source)}', file_row_number=true)"


def _run(c, sql, args, deadline):
    stop = threading.Timer(max(0.1, deadline - time.time()), c.interrupt)
    stop.start()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        stop.cancel()


def locate(source, urls, deadline):
    """{url: (block, row, MB of that block)} in today's file. Looked up each time, because the file is replaced every day."""
    c = job_list.connect()
    try:
        sizes = _run(
            c,
            f"""SELECT row_group_id, any_value(row_group_num_rows), sum(total_compressed_size) / 1e6
                FROM parquet_metadata('{job_list.BASE.format(source)}') WHERE path_in_schema = 'description' GROUP BY 1 ORDER BY 1""",
            [],
            deadline,
        )
        starts, n = [], 0
        for _, size, _ in sizes:
            starts.append(n)
            n += size
        rows = _run(c, f"SELECT url, file_row_number FROM {_file(source)} WHERE url IN (SELECT unnest($1))", [list(urls)], deadline)
        out = {}
        for u, i in rows:
            b = bisect.bisect_right(starts, i) - 1
            out[u] = (b, i, sizes[b][2])
        return out
    finally:
        c.close()


def best_blocks(rows, budget):
    """The (source, block) pairs to read: each place in turn gets the one with most of its ads per MB, exact titles counting more
    than broad ones, until the budget is spent. The first one is always read."""
    worth, size = defaultdict(lambda: defaultdict(int)), {}
    for r in rows:
        key = (r["ats"], r["block"])
        size[key] = r["mb"]
        worth[r["place"]][key] += 1 if r.get("tier") else 5
    queues = [sorted(w, key=lambda k: (-w[k] / (size[k] + 0.5), k)) for _, w in sorted(worth.items())]
    out, spent = set(), 0.0
    while any(queues):
        for q in queues:
            while q:
                k = q.pop(0)
                if k not in out and (not out or spent + size[k] <= budget):
                    out.add(k)
                    spent += size[k]
                    break
    return out


def plan(rows, deadline=None):
    """Mark where each of these ads' text is ("block", "row", "mb") and which ones have to wait ("far"). Returns (rows, errors);
    ads that are no longer in today's file have closed and are left out."""
    until = min(time.time() + LOOKUP, deadline or float("inf"))
    urls, errors, at = defaultdict(set), [], {}
    for r in rows:
        if r["ats"] in SOURCES:
            urls[r["ats"]].add(r["url"])

    def one(source):
        try:
            at.update({(source, u): p for u, p in locate(source, urls[source], until).items()})
        except Exception as e:  # noqa: BLE001  the other sources go on without it
            errors.append(f"{source}: {type(e).__name__}, left out")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(one, sorted(urls)))
    rows = [r for r in rows if r["ats"] not in SOURCES or (r["ats"], r["url"]) in at]
    mine = [r for r in rows if r["ats"] in SOURCES]
    for r in mine:
        r["block"], r["row"], r["mb"] = at[r["ats"], r["url"]]
    near = best_blocks(mine, BUDGET)
    for r in mine:
        r["far"] = (r["ats"], r["block"]) not in near
    return rows, errors


def texts(rows, deadline):
    """{url: text} for ads that plan() has placed. Block by block, so what arrived before the deadline is kept."""
    out, todo = {}, defaultdict(list)
    for r in rows:
        todo[r["ats"], r["block"]].append(r)
    if not todo:
        return out
    base = job_list.connect()
    try:
        base.execute("SET parquet_metadata_cache=true")

        def one(item):
            (source, _), ads = item
            if time.time() >= deadline:
                return
            c = base.cursor()
            try:
                sql = f"SELECT url, description FROM {_file(source)} WHERE file_row_number IN ({', '.join(str(int(r['row'])) for r in ads)})"
                want = {r["url"] for r in ads}  # if the file was replaced meanwhile, the row now holds another ad
                out.update({u: d for u, d in _run(c, sql, [], deadline) if u in want and d})
            except Exception:  # noqa: BLE001  a slow or failed block: those ads count as unread
                pass
            finally:
                c.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(one, sorted(todo.items(), key=lambda t: -len(t[1]))))
    finally:
        base.close()
    return out
