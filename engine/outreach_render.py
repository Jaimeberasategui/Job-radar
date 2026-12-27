"""Render data/outreach.json into a readable Outreach.md next to the week's PDFs.

  python -I outreach_render.py --person <slug>

data/outreach.json: [{company, job_title, job_url, bucket, rank,
   contacts: [{name, title, email, email_verified, linkedin, owns_hire ("high"|"medium"|"low"), owns_hire_why,
               recent: {date, kind ("own post"|"repost"|"company news"|"none found"), text, url},
               do_not_contact (bool), draft_lang, draft_subject, draft_body}]}]
Drafts are never sent by the agent; the person sends them.
"""

import json
import sys
from datetime import date
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, OUT  # noqa: E402


def main():
    items = json.loads((DATA / "outreach.json").read_text(encoding="utf-8"))
    lines = [
        f"# Outreach drafts, {date.today().isoformat()}",
        "",
        "Drafts only, nothing has been sent. Check each one, attach your CV and send it yourself.",
        "",
    ]
    for it in sorted(items, key=lambda x: ({"spain": 0, "europe": 1, "remote": 2}.get(x.get("bucket"), 3), x.get("rank", 9))):
        lines += [f"## {it['company']}: {it['job_title']}", f"Posting: {it.get('job_url', '')}", ""]
        for c in it.get("contacts", []):
            v = "verified" if c.get("email_verified") else "unverified"
            lines += [
                f"### {c['name']}, {c['title']}",
                f"- Email: {c.get('email') or 'not found'} ({v})  ·  LinkedIn: {c.get('linkedin', '')}",
                f"- Owns the hire: **{c.get('owns_hire', '?')}**, {c.get('owns_hire_why', '')}",
            ]
            r = c.get("recent") or {}
            lines.append(f"- Recent ({r.get('kind', 'none found')}, {r.get('date', '')}): {r.get('text', '')} {r.get('url', '')}".rstrip())
            if c.get("do_not_contact"):
                lines.append("- ⚠️ Asks not to be contacted directly. No draft.")
            elif c.get("draft_body"):
                lines += ["", f"**Subject:** {c.get('draft_subject', '')}", "", c["draft_body"]]
            lines.append("")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "Outreach.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {OUT / 'Outreach.md'} ({sum(len(i.get('contacts', [])) for i in items)} contacts)")


if __name__ == "__main__":
    main()
