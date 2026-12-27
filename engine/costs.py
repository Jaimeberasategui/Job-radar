"""What each paid step cost, one line per step in people/<name>/data/costs.jsonl. Estimates from list prices;
the bills in your Claude, treg and Firecrawl accounts are the exact figures."""

import json
from datetime import datetime
from pathlib import Path


def add(data_dir, label, usd, **extra):
    row = {"at": datetime.now().isoformat(timespec="seconds"), "step": label, "usd": round(usd, 5), **extra}
    with open(Path(data_dir) / "costs.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def rows(data_dir):
    p = Path(data_dir) / "costs.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def report(data_dir, start=0, title="This search cost"):
    """Print the steps recorded after line `start`, and their total."""
    new = rows(data_dir)[start:]
    if not new:
        return 0
    total = sum(r["usd"] for r in new)
    print(f"\n{title} about ${total:.2f}:")
    for r in new:
        credits = f"  + {r['credits']} Firecrawl credits" if r.get("credits") else ""
        print(f"  {r['step']:<28} ${r['usd']:.3f}{credits}")
    return total
