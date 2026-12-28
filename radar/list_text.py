"""Ad texts that come from the daily dataset itself instead of the ad's own page.

EURES (the EU's job portal) asks robots to wait ten seconds between pages, and Bizneo's pages don't hold the text. The dataset
has both. It is one big file per source, cut into blocks (about 8 MB of text each in EURES), and a block is the least that can
be downloaded. So plan() finds which blocks hold a search's ads and marks the ones outside the best few as "far": they wait
until the person asks for more, when plan() chooses again.
"""

import bisect
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from . import job_list

SOURCES = {"eures", "bizneo"}
BLOCKS = 12  # blocks of one source read per search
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
    """{url: (block, row)} in today's file. Looked up each time, because the file is replaced every day."""
    c = job_list.connect()
    try:
        sizes = _run(c, f"SELECT DISTINCT row_group_id, row_group_num_rows FROM parquet_metadata('{job_list.BASE.format(source)}') ORDER BY 1", [], deadline)
        starts, n = [], 0
        for _, size in sizes:
            starts.append(n)
            n += size
        rows = _run(c, f"SELECT url, file_row_number FROM {_file(source)} WHERE url IN (SELECT unnest($1))", [list(urls)], deadline)
        return {u: (bisect.bisect_right(starts, i) - 1, i) for u, i in rows}
    finally:
        c.close()


def best_blocks(rows, limit):
    """The blocks to read: each place in turn gets the one with most of its ads, exact titles counting more than broad ones."""
    worth = defaultdict(lambda: defaultdict(int))
    for r in rows:
        worth[r["place"]][r["block"]] += 1 if r.get("tier") else 5
    queues = [[b for b, _ in sorted(blocks.items(), key=lambda x: (-x[1], x[0]))] for _, blocks in sorted(worth.items())]
    out = []
    while len(out) < limit and any(queues):
        for q in queues:
            while q and q[0] in out:
                q.pop(0)
            if q and len(out) < limit:
                out.append(q.pop(0))
    return set(out)


def plan(rows, deadline=None):
    """Mark where each of these ads' text is ("block", "row") and which ones have to wait ("far"). Returns (rows, errors); ads
    that are no longer in today's file have closed and are left out."""
    until = min(time.time() + LOOKUP, deadline or float("inf"))
    gone, errors = set(), []
    for source in sorted(SOURCES):
        mine = [r for r in rows if r["ats"] == source]
        if not mine:
            continue
        try:
            at = locate(source, {r["url"] for r in mine}, until)
        except Exception as e:  # noqa: BLE001  the other sources go on without it
            errors.append(f"{source}: {type(e).__name__}, left out")
            at = {}
        gone |= {r["url"] for r in mine if r["url"] not in at}
        mine = [r for r in mine if r["url"] in at]
        for r in mine:
            r["block"], r["row"] = at[r["url"]]
        near = best_blocks(mine, BLOCKS)
        for r in mine:
            r["far"] = r["block"] not in near
    return [r for r in rows if r["url"] not in gone], errors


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

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(one, sorted(todo.items(), key=lambda t: -len(t[1]))))
    finally:
        base.close()
    return out
