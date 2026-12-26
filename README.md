# Job radar

A job-search assistant you run on your own computer, from your own CV.

Open the app, drop in your CV and answer six quick questions about what you want. It works for any field and any
country: nursing in Texas, engineering in Stuttgart, teaching in Seville or data roles in Madrid. It finds roles that fit,
scores every one on a **match matrix** built from your CV and your answers, checks which employers are growing, and picks
your **15 best opportunities** (5 in your home country, 5 elsewhere in your region, 5 remote or hybrid), each with the reasons.
For each pick it makes **a tailored copy of your own CV PDF**: same file, same layout and fonts, with a few lines lightly
reworded and your bullets reordered for that role. Then it builds a page with:

- what you're looking for, and your 15 picks with reasons, growth, pay and the tailored CV;
- your match matrix: every role scored on six criteria, weighted by what you said matters most, sortable;
- the 50 companies hiring for you, on an interactive map (Spain down to the municipality; the rest of Europe by city);
- what each ad asks for next to your CV (skills, languages, degree, years), with the ad's own words;
- a report per company, and a tracker for what you applied to and what came back (replies, interviews, offers),
  with reply rates for tailored vs standard CVs;
- people to reach out to for each pick: who joined that company in the last 6 months, who works there now in a similar
  role, who recruits for it or, if nobody turns up, who does similar work elsewhere, with their LinkedIn, a first note you edit and, on request, their work email. Nothing is ever sent;
- control over your CV: see each change and why, undo any of them, use your own CV instead, or upload a newer one any time;
- your past searches: a new one replaces the page, but the earlier picks and their CVs stay, under "Your last searches".

There is no hosted service. You run it yourself with your own accounts and keys, and your data stays in `people/<you>/`
on your computer.

## What it costs you

You pay the services directly. A typical search costs up to about **$0.80**:

| Service | Used for | Typical cost per run |
|---|---|---|
| [Claude API](https://platform.claude.com) | reading your CV, classifying companies, picking the 15 and tailoring | ~$0.30 |
| [treg](https://treg.to) | LinkedIn job search, company headcount growth, office locations | ~$0.10–0.15 |
| treg | people who joined your picks' companies recently ($0.009 per person found) | up to $0.30 |
| treg | people who work at or recruit for those companies, when nobody joined recently | free |
| [Stapply's open job dataset](https://github.com/kalil0321/ats-scrapers) (no account) | jobs on employers' own hiring systems, such as Greenhouse, Lever, Ashby and Workday | free |
| [Firecrawl](https://www.firecrawl.dev) (optional) | employers' own job pages, beyond LinkedIn | up to ~100 credits, plus Claude reading the pages |

Reading your CV is paid once, when you upload it. The people search stops at `RADAR_PEOPLE_BUDGET`
(default $0.30 a run), keeps what it finds for 30 days, and can be skipped with `--no-people`. Work emails are looked up one at
a time when you ask: free sources first, and paid ones (about $0.02) only if you say so. Looking for the hiring manager is optional and extra: up to 20 web searches
($0.20) plus Claude reading the pages. Each search ends with what every step cost, also kept in
`people/<you>/data/costs.jsonl`. These are estimates from list prices; your accounts show the exact amounts.

Claude Opus picks the jobs and tailors the CVs; Claude Haiku, about 20 times cheaper, sorts the companies. Change them with
`RADAR_MODEL` and `RADAR_SMALL_MODEL` in `.env`. To spend less, search once a week (each search covers the past week's
posts) and leave contacts off until you know which companies you like.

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

That's two accounts: Claude and treg. A third, Firecrawl, is optional: put `FIRECRAWL_API_KEY` in `.env` and each search also
covers employers' own job pages (Greenhouse, Lever, Workday, SmartRecruiters, NHS Jobs, USAJOBS and others). Claude keeps
only single, open jobs in the places you chose. `FIRECRAWL_MAX_CREDITS` sets the limit per search (default 100). If
Firecrawl fails or runs out of credits, the search carries on with LinkedIn.

## Run it

```sh
python -m radar app
```

This opens **http://localhost:8770** in your browser. The intro shows what's installed and what's missing; press **Start**, then:

1. **Drop in your CV** (PDF) and your first name. It starts reading the CV straight away.
2. **Answer six questions** while it reads: which roles, where (your first pick is your priority; add any city),
   what kind of company, what level, your minimum pay, and what matters most (up to three).
   You can also ask it to find people to contact.
3. **Watch it run** (5–10 minutes). When it's done, your results page opens.

From the results page, **Change my answers** takes you back to the questions; tick *Reuse my last job search* to re-rank
and re-pick without paying for a new scan. The app only listens on your own computer (127.0.0.1).

### The match matrix

Every role gets six scores from 0 to 100:

| Criterion | From |
|---|---|
| Fits your CV | skills from your CV in the posting, seniority and years asked, languages required |
| Role you want | how close the title is to the roles you picked, using role families written for your field |
| Where you want | your priority city, other places you picked, remote |
| Employer type | startup / scale-up / established company / public sector or non-profit, against your answer |
| Pay | posted pay (yearly, monthly or hourly, in ~40 currencies) against your minimum, given in your currency; unknown is neutral |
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
python -m radar run alex --no-web                      # skip Firecrawl for this run
python -m radar serve alex                             # open just the results page
python -m radar outcomes alex                          # replies, interviews and offers so far
```

`init` writes `people/alex/data/cv_base.json` (a word-for-word copy of your CV with its layout) and
`people/alex/data/profile.json` (roles, searches, cities, skills; your answers go in its `preferences`). Compare
`people/alex/output/cv/*standard.pdf` with your original; if a word is off, fix it in `cv_base.json` and run
`python -m radar render alex`.

Your tailored CVs are in `people/alex/output/cv/`. Before a new search replaces them, the earlier picks and CVs are kept in
`people/alex/past/<date>/`. They stay until you delete that folder. To see the format without your own CV, look at `people/example/`.

### Using Claude Code instead

If you use [Claude Code](https://claude.com/claude-code), copy `SKILL.md` to `~/.claude/skills/job-radar/SKILL.md` and
say *"run the radar for ~/Documents/my_cv.pdf"*. Claude does the judgement steps in the session, and the same
`engine/` scripts do the rest.

## How tailoring stays honest

Tailored CVs are your own PDF, edited in place (`engine/cvdoc.py`). Nothing is re-typeset: fonts, colours, columns,
lines, photos and links stay exactly as they were. Only two kinds of change are possible, and code checks every one:

1. **Light rewording of up to 4 lines** (your summary or objective, a bullet, a skills line), to echo the posting's
   language. Rejected if it changes or drops a number, adds a name, tool or term that isn't already in your CV, rewrites
   too much (most words must stay), moves a bold lead-in, or no longer fits in the same lines.
2. **Reordering** the bullets in a list, or the items in a skills line, so the most relevant come first.

Every tailored PDF is then read back and compared word by word with your CV; if anything differs from what was
allowed, that change is dropped and the rest is kept. On the results page, each tailored CV opens next to "What changed
from your CV": every reworded line with the words removed and added, the section it sits in and why it was changed,
each reordered list, and the suggestions that were not made, with the reason.

Set a role's status on the page (Applied, Got a reply, Interviewing, Offer) and "Your applications" keeps count. In
the app it is saved to `people/alex/data/tracker.json`, so it adds up across runs.

If your PDF has no text layer (a scanned image), the older route is used: your CV is rebuilt from a structured copy in
a matching layout, and only the objective's "seeking" sentence and the order of bullets and skills can change.

To check the editor on many layouts at once: `python tests/check_tailoring.py [more.pdf ...]` reorders every list and
rewords a line in each CV in `tests/cvs/` (28 fictional CVs from 20 countries: one or two columns, tables, photos, icons,
timelines, nested bullets, links, two pages, made with Word or a browser, in Latin, Greek, Cyrillic, Japanese and Arabic
script) and writes before/after images to `tests/out/`. It fails if a pixel changes outside the edited blocks, a bullet,
character or link is lost, or a CV does worse than in `tests/baseline.json`. `python tests/test_regressions.py` holds one
test per bug found so far.

Arabic and Hebrew CVs are read and matched, but their PDF is left as it is: right-to-left text isn't edited yet.

## Help make it work for more CVs

CV layouts vary a lot. The most useful contribution is **real CVs, anonymised and shared with the owner's consent**, from
fields and countries not yet covered, especially ones made in Word, Google Docs, Canva, LaTeX, Europass, Pages or
Overleaf, with two columns, tables, icons or photos. Replace names, contact details and employers with fictional ones
(keep the layout), run `python tests/check_tailoring.py your.pdf`, and open an issue with the before/after image if
anything looks off.

## Hiring managers (optional, off by default)

Tick *Find who is hiring?* in the app, or use `--contacts`. It asks Claude, with web search, to find the likely hiring manager and their manager at your top companies
from public pages, note one recent post or news item, and draft a short email in your voice. It **never guesses email
addresses and never sends anything**. The page shows the drafts; you decide whether and how to reach out.

## Be responsible

- **Job data** comes from LinkedIn through treg, from a public dataset of employers' hiring systems (your searches stay on your computer; the chosen jobs' own pages are then opened) and, if you turn it on, employers' job pages through Firecrawl. Use it for your own job search and respect the sites' terms.
- **People and contacts** are real people, and their profile data comes from a third-party source that can be out of date. Keep what you store to what you need, don't share it, and delete
  it when you're done (`people/<you>/data/people.json` and `outreach.json`). In the EU, GDPR applies to you as the person keeping it.
- **Check everything before you send it.** The picks and drafts are suggestions; the model can be wrong.

## How it works

```
radar/            the app (app.py), the CLI, and the Claude API steps (read CV, classify, pick + tailor, contacts)
radar/open_jobs.py free job source: employers' hiring systems (public dataset, read with DuckDB)
radar/web_jobs.py optional job source (Firecrawl)
radar/people.py   people at each pick's company, or in similar work elsewhere (treg)
engine/match.py   the match matrix
engine/requirements.py   what an ad asks for, compared with the CV (text rules, no AI)
engine/           the mechanical steps:
  fetch_jobs.py     LinkedIn searches from profile.json (treg)
  build.py          scoring against the profile; candidates, shortlist, final list of 50 companies
  research_growth.py  headcount growth (treg, cached 60 days in shared/)
  cvdoc.py          edits the person's own CV PDF in place (reword / reorder, with checks)
  cv_render.py      makes the tailored PDFs (cvdoc), or re-renders a structured copy for scanned CVs
  enrich_site.py    office locations and logos (treg places, cached in shared/)
  outreach_render.py  Outreach.md from the contacts
  site.py           assembles people/<name>/site/
  build_geo.py      one-off: rebuilds the map files from es-atlas and world-atlas
web/intro.html    the intro: what it does, what's installed, Start
web/app.html      the app: CV upload, questions, progress
web/index.html    the results page (plain HTML/JS, no build step)
shared/           company caches and map files every person reuses
people/<name>/    one folder per person: cv.pdf, data/, output/, site/  (ignored by git, except people/example/)
```

The map's detailed level (communities and municipalities) covers Spain. Other European countries appear on the Europe
map; outside Europe the map has no outline yet, so use the list and the matrix there.

## Credits and licenses

- Code: MIT, see `LICENSE`.
- Spanish boundaries: [es-atlas](https://github.com/martgnz/es-atlas) (MIT), built from data by the
  [Instituto Geográfico Nacional](https://www.ign.es), CC BY 4.0.
- Countries: [world-atlas](https://github.com/topojson/world-atlas) (ISC), from [Natural Earth](https://www.naturalearthdata.com) (public domain).
- Company logos are fetched at run time from each company's site icon and are not part of this repository.
