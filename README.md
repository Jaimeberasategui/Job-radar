# Job radar

A job-search assistant you run on your own computer, from your own CV.

Open the app, drop in your CV and answer a few quick questions about what you want. It works for any field and any
country: nursing in Texas, engineering in Stuttgart, teaching in Seville or data roles in Madrid. It finds roles that fit,
scores every one on a **match matrix** built from your CV and your answers, checks which employers are growing, and picks
your **15 best opportunities**, spread over the places you chose, each with the reasons. The rest are ranked below them.
For each pick it makes **a tailored copy of your own CV PDF**: same file, same layout and fonts, with a few lines lightly
reworded and your bullets reordered for that role. Then it builds a page with:

- what you're looking for, and your 15 picks with reasons, growth, pay and the tailored CV;
- your match matrix: every role scored on six criteria, weighted by what you said matters most, sortable;
- every other role that fits, ranked: up to 100 at first, and **Find more roles** adds the next 50 for as long as there are any;
- the companies hiring for you, on a street map: at the address in their own job ad, or marked as "city only";
- the skills that would open more doors, named as precisely as the ads do ("cold calling", not "sales"), with a free
  certificate or badge when there is one (`shared/certificates.json`): the must-haves your CV lacks most often, and where one is the only gap;
- what each ad asks for next to your CV (skills, languages, degree, years), with the ad's own words;
- a report per company, and a tracker for what you applied to and what came back (replies, interviews, offers),
  with reply rates for tailored vs standard CVs;
- control over your CV: see each change and why, undo any of them, use your own CV instead, or upload a newer one any time;
- **any job you found yourself**: paste the ad's text and it gets a score, the reasons and your adapted CV too. Links aren't
  opened and no job board is read. It stays on the page after a new search until you remove it;
- your past searches: a new one replaces the page, but the earlier picks and their CVs stay, under "Your last searches".

There is no hosted service. You run it yourself with your own accounts and keys, and your data stays in `people/<you>/`
on your computer.

## What it costs you

You pay the services directly. A typical search costs about **$0.30**:

| Service | Used for | Typical cost per run |
|---|---|---|
| [Claude API](https://platform.claude.com) | reading your CV, classifying companies, picking the 15 and tailoring | ~$0.20 |
| [Stapply's open job dataset](https://github.com/kalil0321/ats-scrapers) (no account) | about 4.5 million open jobs, 2.1 million of them in the US and 1.6 million in Europe: 82 hiring systems and career sites employers use, such as Greenhouse, Workday, SmartRecruiters and SuccessFactors, plus [EURES](https://eures.europa.eu), the EU's job portal | free |
| [treg](https://treg.to) (optional) | company headcount growth | a few cents |
| [Firecrawl](https://www.firecrawl.dev) (optional) | employers' job pages outside those systems | up to ~100 credits, plus Claude reading the pages |

Reading your CV is paid once, when you upload it. Each search ends with what every step cost, also kept in
`people/<you>/data/costs.jsonl`. These are estimates from list prices; your accounts show the exact amounts.

Claude Opus reads your CV; Claude Sonnet, at half the price, picks the jobs and tailors the CVs; Claude Haiku, about 40
times cheaper than Opus, sorts the companies and reads the job pages Firecrawl finds. Change them with `RADAR_MODEL`,
`RADAR_PICK_MODEL` and `RADAR_SMALL_MODEL` in `.env`.

Shared caches (`shared/`) make later runs cheaper: companies already researched aren't looked up again.

## Set up

Python 3.10 or later, and Chrome, Chromium or Edge (to print the CV PDFs).

```sh
git clone https://github.com/<you>/job-radar.git
cd job-radar
pip install -r requirements.txt
cp .env.example .env          # then edit it if you need to
ant auth login                # Claude API sign-in (or put ANTHROPIC_API_KEY in .env)
treg login                    # optional: https://treg.to, for company growth
python -m radar check         # says what's missing
```

Only Claude needs an account. Firecrawl is optional: put `FIRECRAWL_API_KEY` in `.env` and each search also covers job pages
outside the usual hiring systems (hospitals, universities, public bodies). Claude keeps only single, open jobs in the places
you chose. `FIRECRAWL_MAX_CREDITS` sets the limit per search (default 100). If Firecrawl fails or runs out of credits, the
search carries on without it.

## Run it

```sh
python -m radar app
```

This opens **http://localhost:8770** in your browser. The intro shows what's installed and what's missing; press **Start**, then:

1. **Drop in your CV** (PDF) and your first name. It starts reading the CV straight away.
2. **Answer the questions** while it reads: what you are looking for, whether you are working now and when you could start,
   which roles, where, what level, what kind of employer, what matters most and your minimum pay. Search for any job title, city or country; nothing is ticked for you, and
   ideas from your CV are shown apart.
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

The match is a weighted average. Your CV and the role weigh most by default; each of your "what matters most" picks,
what you are looking for and how long you have been looking add weight. The matrix picks the shortlist; Claude then reads the shortlisted postings with your CV and your answers
and chooses the final 15. See `engine/match.py`.

### Where the jobs come from

Once a day the app copies the public list of open jobs (about 75 MB, `radar/job_list.py`) and searches that copy, so what you look
for is never sent anywhere. The ads that match are then read on each employer's own page, up to 800 per search; one that is gone
or has ended is left out. When a city has few matches, the same roles in the rest of its country are added, marked "outside the
places you chose". Narrow searches can still find fewer than 50 roles: the page says so and never fills up with roles that don't fit.

`RADAR_PLAN=free` in `.env` shows the page as a free account would see it: the first 15 roles, and the number of the others. The
others are left out by the server, not hidden by the page. There is no payment in the project.

### Several people, one app

`python -m radar app --accounts` asks people to sign in. Each one sees only their own CV, searches and applications.
Without `--accounts` the app works as before, with no sign-in, and needs none of this.

Sign-in and the database are [AWS Amplify](https://docs.aws.amazon.com/amplify/latest/userguide/backend-local.html)'s. On your own
computer they run in Docker, with no AWS account and no cost. You need Docker and the AWS command line (2.44 or later). In this
folder, start them and leave them running, then start the app:

```sh
aws amplifygen3 local run
python -m radar app --accounts
```

```
python -m radar invite 3                          three links, each makes one account within 14 days
python -m radar accounts                          who has an account, and what they have left this week
python -m radar accounts --give alex alex@example.com   hand people/alex, made without accounts, to that person
```

Each person may start 3 searches, 5 CV readings and 10 jobs of their own in 7 days, and everyone together 10 searches a day.
Failed ones are given back. `.env.example` lists the settings that change this. LinkedIn and people lookups are always off
with accounts on. The app still listens only on your own computer: putting it online also needs https and a server.

- **Passwords** are kept by Amplify, never by this app. "Forgot your password?" sends an email. On your own computer no email
  leaves it: open http://localhost:8025 to read them.
- **Who may see what** is decided twice: by the app for every request, and by the database's own rules (`migrations/`).
- **Files** stay in `people/`. With `RADAR_BUCKET` set, each person's folder is also kept in that private S3 bucket.
- **The admin page**, `/admin`, is only for the account whose email is in `RADAR_ADMIN`; for anybody else it doesn't exist. It
  shows who joined, how much they use it, how searches end and what they cost, makes and cancels invitations, changes a person's
  weekly limit and pauses new searches. It never shows a CV, answers or which jobs somebody opened. The page where people join
  tells them this.
- **On AWS** the same app runs as two Lambda functions from one image (`Dockerfile`, `radar/cloud.py`): one answers the pages, the
  other does the searches, so closing the page doesn't stop one. Files are then kept in S3 and progress in the database.
- **To test the database rules** as well, see the top of `tests/test_accounts.py`. The usual checks use a stand-in for Amplify.

### Match levels and missing skills

**Strong match**, **Good match** and **Stretch** say how many of an ad's must-haves your CV shows, by text rules with no AI. A
missing language, degree or years of experience is never a strong match. It is **not a chance of being hired**: nobody can
know that from two texts. As you mark what you applied to, "Your applications" shows the reply rate of each level, so you
can see whether they mean anything for you.

### From the command line

The app runs these same commands:

```sh
python -m radar init alex --cv ~/Documents/my_cv.pdf   # read the CV, set up the search
python -m radar run alex                               # scan, score, pick 15, tailor CVs, build the page
python -m radar run alex --skip-scan                   # same, reusing the last scan
python -m radar run alex --no-web                      # skip Firecrawl for this run
python -m radar more alex                              # show more roles from the last search (free)
python -m radar add alex ad.txt                        # score an ad you found and adapt the CV to it (one Claude call)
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

## Changing the code

Every push and pull request runs the checks in `.github/workflows/checks.yml`: style, format, types, tests, known problems in the
packages used, and a search for keys or personal files. The same checks run before each commit once you turn them on:

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt    # .venv/bin/python on Mac and Linux
git config core.hooksPath .githooks
```

`python tests/check.py` runs them by hand, and `ruff format .` fixes the format.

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

Press **Apply** and the page asks whether you sent it. "Your applications" is a board by stage (To apply, Applied, Got a reply,
Interviewing, Offer) with dates, a next step for each role and a reminder after 10 days without a reply. In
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

## Where the data comes from, and what is off

| What | Source | Terms |
|---|---|---|
| Jobs | employers' own public job pages, found through Stapply's dataset | dataset CC0; ad texts come from the dataset or from the employer's page; pages are read a few at a time and a site that says "slow down" is left alone |
| Jobs from [EURES](https://eures.europa.eu), the EU's job portal | the same dataset, text included; its website is never read by the app | © European Labour Authority, [reuse allowed with credit](https://eures.europa.eu/eures-legal-notice_en); the credit is on the results page |
| Office addresses | the job ad itself | shown with a link to the ad |
| Spanish addresses on the map | [CartoCiudad](https://www.cartociudad.es) (IGN/CNIG) | CC BY 4.0 |
| Cities | [GeoNames](https://www.geonames.org) | CC BY 4.0 |
| Street map | [OpenFreeMap](https://openfreemap.org), OpenMapTiles, OpenStreetMap | free, credit required, no guarantee that it stays up; without it an outline map is shown |

Google Maps is not used: its terms don't allow keeping its places or showing them on another map.

Two things are in the code but **off**, because they carry a risk. Turn them on in `.env` only for yourself, never in a version
other people use:

- `RADAR_LINKEDIN=1` searches LinkedIn through treg. LinkedIn's user agreement forbids automated copying.
- `RADAR_CONTACTS=1` looks up people at your picks' companies and drafts notes to them (nothing is ever sent). That is personal
  data about people who didn't ask for it: in the EU, GDPR makes you responsible for it. Keep little, don't share it, and delete
  `people/<you>/data/people.json` and `outreach.json` when you're done. `RADAR_PEOPLE_BUDGET` caps the cost.

**Check everything before you send it.** The picks and CV changes are suggestions; the model can be wrong.

## How it works

```
radar/            the app (app.py), the CLI, and the Claude API steps (read CV, classify, pick + tailor, contacts)
radar/open_jobs.py the job source: employers' hiring systems (public dataset, read with DuckDB)
radar/web_jobs.py optional job source (Firecrawl)
radar/people.py   off by default: people at each pick's company (treg)
engine/switches.py  what is off by default, and why
engine/places.py  where each job is, from open data
engine/match.py   the match matrix
engine/requirements.py   what an ad asks for, compared with the CV (text rules, no AI)
engine/           the mechanical steps:
  fetch_jobs.py     off by default: LinkedIn searches (treg)
  build.py          scoring against the profile; candidates, shortlist, final list of 50 companies
  research_growth.py  headcount growth (treg, cached 60 days in shared/)
  cvdoc.py          edits the person's own CV PDF in place (reword / reorder, with checks)
  cv_render.py      makes the tailored PDFs (cvdoc), or re-renders a structured copy for scanned CVs
  enrich_site.py    places and logos
  outreach_render.py  Outreach.md from the contacts
  site.py           assembles people/<name>/site/
  build_geo.py      one-off: rebuilds the outline map from es-atlas and world-atlas
  build_cities.py   one-off: rebuilds shared/cities.tsv from GeoNames
web/intro.html    the front page: slogan with jobs orbiting a globe, offers sifted by themselves, features, who it's for, how it works, questions, Try it free
web/app.html      the app: CV upload, questions, progress
web/account.html  sign in, create an account, what is left, delete everything
web/index.html    the results page (plain HTML/JS, no build step)
shared/           company caches and map files every person reuses
people/<name>/    one folder per person: cv.pdf, data/, output/, site/  (ignored by git, except people/example/)
```

The street map works for any country. Outside Spain, a company is placed at its street address only when the ad gives the
coordinates; otherwise it sits on its city, marked as such.

## Credits and licenses

- Code: MIT, see `LICENSE`.
- Spanish boundaries: [es-atlas](https://github.com/martgnz/es-atlas) (MIT), built from data by the
  [Instituto Geográfico Nacional](https://www.ign.es), CC BY 4.0.
- Countries: [world-atlas](https://github.com/topojson/world-atlas) (ISC), from [Natural Earth](https://www.naturalearthdata.com) (public domain).
- Street map: [MapLibre GL JS](https://maplibre.org) (BSD-3-Clause, in `web/vendor/`), tiles by [OpenFreeMap](https://openfreemap.org),
  © [OpenMapTiles](https://www.openmaptiles.org/), data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.
- Cities: [GeoNames](https://www.geonames.org), CC BY 4.0. Spanish addresses: CartoCiudad, CC BY 4.0 [ign.es](https://www.ign.es).
- Company logos are fetched at run time from each company's own site and are not part of this repository.
