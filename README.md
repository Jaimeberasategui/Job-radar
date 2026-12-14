# Job radar

A job-search assistant you run on your own computer, from your own CV.

Open the app, drop in your CV and answer six quick questions about what you want. It finds startup and scale-up roles,
scores every one on a **match matrix** built from your CV and your answers, checks which companies are growing, and picks your
**15 best opportunities** (5 in your home country, 5 in Europe's hubs, 5 remote or hybrid), each with the reasons.
For each pick it writes **a version of your CV tailored to that role, in your CV's own format**. Then it builds a page with:

- what you're looking for, and your 15 picks with reasons, growth, pay and the tailored CV;
- your match matrix: every role scored on six criteria, weighted by what you said matters most, sortable;
- the 50 companies hiring for you, on an interactive map (Spain down to the municipality; the rest of Europe by city);
- a report per company, and a saved/applied tracker;
- optionally, people you could write to at your top companies, with a short draft email for each. Nothing is ever sent.

There is no hosted service. You run it yourself with your own accounts and keys, and your data stays in `people/<you>/`
on your computer.

## What it costs you

You pay the services directly. A typical run costs about **$1–3**:

| Service | Used for | Typical cost per run |
|---|---|---|
| [Claude API](https://platform.claude.com) | reading your CV, classifying companies, picking the 15 and tailoring, optional contacts | ~$0.70–2 |
| [treg](https://treg.to) | LinkedIn job search, company headcount growth, office locations | ~$0.05–0.30 |

Shared caches (`shared/`) make later runs cheaper: companies already researched aren't looked up again.

## Set up

Python 3.10 or later, and Chrome, Chromium or Edge (to print the CV PDFs).

```sh
git clone https://github.com/<you>/job-radar.git
cd job-radar
pip install -r requirements.txt
cp .env.example .env          # then edit it if you need to
ant auth login                # Claude API sign-in (or put ANTHROPIC_API_KEY in .env)
treg login                    # https://treg.to, for the job search and company data
python -m radar check         # says what's missing
```

## Run it

```sh
python -m radar app
```

This opens **http://localhost:8770** in your browser:

1. **Drop in your CV** (PDF) and your first name. It starts reading the CV straight away.
2. **Answer six questions** while it reads: which roles, where (your first pick is your priority; add any city),
   what kind of company, what level, your minimum pay, and what matters most (up to three).
3. **Watch it run** (5–10 minutes). When it's done, your results page opens.

From the results page, **Change my answers** takes you back to the questions; tick *Reuse my last job search* to re-rank
and re-pick without paying for a new scan. The app only listens on your own computer (127.0.0.1).

### The match matrix

Every role gets six scores from 0 to 100:

| Criterion | From |
|---|---|
| Fits your CV | skills from your CV in the posting, seniority and years asked, languages required |
| Role you want | how close the title is to the roles you picked |
| Where you want | your priority city, other places you picked, remote |
| Company type | startup / scale-up / corporate, against your answer |
| Pay | posted pay against your minimum (unknown pay is neutral) |
| Company growth | headcount change over 12 months (unknown is neutral) |

The match is a weighted average. Your CV and the role weigh most by default; each of your "what matters most" picks
adds weight. The matrix picks the shortlist; Claude then reads the shortlisted postings with your CV and your answers
and chooses the final 15. See `engine/match.py`.

### From the command line

The app runs these same commands:

```sh
python -m radar init alex --cv ~/Documents/my_cv.pdf   # read the CV, set up the search
python -m radar run alex                               # scan, score, pick 15, tailor CVs, build the page
python -m radar run alex --skip-scan                   # same, reusing the last scan
python -m radar serve alex                             # open just the results page
```

`init` writes `people/alex/data/cv_base.json` (a word-for-word copy of your CV with its layout) and
`people/alex/data/profile.json` (roles, searches, cities, skills; your answers go in its `preferences`). Compare
`people/alex/output/cv/*standard.pdf` with your original; if a word is off, fix it in `cv_base.json` and run
`python -m radar render alex`.

Your tailored CVs are in `people/alex/output/cv/`. To see the format without your own CV, look at `people/example/`.

### Using Claude Code instead

If you use [Claude Code](https://claude.com/claude-code), copy `SKILL.md` to `~/.claude/skills/job-radar/SKILL.md` and
say *"run the radar for ~/Documents/my_cv.pdf"*. Claude does the judgement steps in the session, and the same
`engine/` scripts do the rest.

## How tailoring stays honest

The tailored CVs keep your layout, fonts, sections and wording. Only four things can change, and code checks each one:

1. **one sentence** of your summary or objective (usually the "seeking" sentence) — rejected if more than one changes;
2. **the order of your own bullets** within each job — they must be a reordering of your exact sentences;
3. **the order of your further-experience items**;
4. **the order of your skills** — a new skill is accepted only if that word already appears in your CV.

Nothing else from the model reaches your CV.

## Contacts (optional, off by default)

`--contacts` asks Claude, with web search, to find the likely hiring manager and their manager at your top companies
from public pages, note one recent post or news item, and draft a short email in your voice. It **never guesses email
addresses and never sends anything**. The page shows the drafts; you decide whether and how to reach out.

## Be responsible

- **Job data** comes from LinkedIn through treg. Use it for your own job search and respect the sites' terms.
- **Contacts** are real people. If you use `--contacts`, keep what you store to what you need, don't share it, and delete
  it when you're done (`people/<you>/data/outreach.json`). In the EU, GDPR applies to you as the person keeping it.
- **Check everything before you send it.** The picks and drafts are suggestions; the model can be wrong.

## How it works

```
radar/            the app (app.py), the CLI, and the Claude API steps (read CV, classify, pick + tailor, contacts)
engine/match.py   the match matrix
engine/           the mechanical steps:
  fetch_jobs.py     LinkedIn searches from profile.json (treg)
  build.py          scoring against the profile; candidates, shortlist, final list of 50 companies
  research_growth.py  headcount growth (treg, cached 60 days in shared/)
  cv_render.py      renders CVs in the person's own layout; HTML + PDF
  enrich_site.py    office locations and logos (treg places, cached in shared/)
  outreach_render.py  Outreach.md from the contacts
  site.py           assembles people/<name>/site/
  build_geo.py      one-off: rebuilds the map files from es-atlas and world-atlas
web/app.html      the app: intro, CV upload, questions, progress
web/index.html    the results page (plain HTML/JS, no build step)
shared/           company caches and map files every person reuses
people/<name>/    one folder per person: cv.pdf, data/, output/, site/  (ignored by git, except people/example/)
```

The map's detailed level (communities and municipalities) covers Spain. Other countries appear on the Europe map.

## Credits and licenses

- Code: MIT, see `LICENSE`.
- Spanish boundaries: [es-atlas](https://github.com/martgnz/es-atlas) (MIT), built from data by the
  [Instituto Geográfico Nacional](https://www.ign.es), CC BY 4.0.
- Countries: [world-atlas](https://github.com/topojson/world-atlas) (ISC), from [Natural Earth](https://www.naturalearthdata.com) (public domain).
- Company logos are fetched at run time from each company's site icon and are not part of this repository.
