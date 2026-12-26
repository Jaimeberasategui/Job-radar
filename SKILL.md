---
name: job-radar
description: Run the job radar for anyone's CV - scan startup jobs, research the companies, pick 15 (5 per area), tailor CVs in the person's own format, find the people to contact, draft emails, and build the map site. One-off, not weekly.
---

# Job radar: one run for one CV

Trigger: "run the radar for <path to CV.pdf>" (or a new CV for someone already in people/).
Everything lives in `~/job-radar`: engine/ (code), shared/ (company caches, map, logos everyone reuses),
people/<slug>/ (one folder per person), web/index.html (the page every person's site uses).
Run Python as `python -I engine/<script>.py --person <slug>` from ~/job-radar.

## Rules
- Never invent CV facts. Tailoring only reorders the person's own bullets, rewrites ONE sentence of the
  objective/summary (what they are seeking), reorders further-experience items and the skills line.
  Layout, fonts, sections and wording stay the person's own.
- Never send an email or message. Drafts only.
- Budget per run: treg about $0.15, Firecrawl 250 credits. Ask before Apollo.
- The person's contact details stay in their folder; never send them to an outside service.

## Steps
1. **Folder.** `people/<slug>/` with `cv.pdf` copied in. Read the PDF (text + fonts with PyMuPDF: `fitz`).
2. **profile.json** (data/): name, first_name, looking_for (one line), level, years_experience, languages
   (ISO codes he/she can work in), places_label, role_labels, queries_core / queries_hubs (LinkedIn searches that fit
   the CV and seniority), buckets (3: home country, Europe, remote), locations (label, LinkedIn location string,
   queries core|hubs, bucket, boost for the priority city), skills_plus ([regex, points, label] from the CV),
   developer_light_only, keep_companies 50, picks_per_bucket 5. Copy people/example/data/profile.json as the model.
3. **cv_base.json** (data/): a word-for-word structured copy of the CV with its style (font, page size, margins,
   sizes measured from the PDF) - see the docstring of engine/cv_render.py for the schema. Render
   `cv/base.html` once and compare it side by side with the original PDF until it matches.
4. **Scan:** `python -m radar run <name>` does this from employers' own pages (radar/open_jobs.py) -> data/raw.json.
   LinkedIn (`fetch_jobs.py`) only with RADAR_LINKEDIN=1 and only for the person's own use: LinkedIn forbids automated copying.
5. **Classify:** `build.py --candidates` -> data/to_classify.json; add each to shared/companies.json
   as {type: startup|scaleup|corporate|agency|other, note, domain}. Shared, so later people reuse it.
6. **Research growth:** `build.py --shortlist`, then `research_growth.py` for the shortlisted companies (shared cache).
7. **Pick 15:** 5 per bucket, one per company, best fit to the CV with written reasons, a growth note and a salary note.
   Save data/top15.json as [{id, bucket, rank, company, title, reasons[], growth_note, salary_note, tailor, tailoring}].
8. **CVs:** `cv_render.py` -> site/cv/*.html and output/cv/*.pdf. Every PDF must be one page. The earlier search is kept in past/ first.
9. **People to contact** (only with RADAR_CONTACTS=1, off by default: it is personal data). For each top company, the hiring manager for the role and their manager
   (`people_company_search`), verified work email (`people_company_enrich`), one recent post or company news,
   and a short draft in the person's voice. Save data/outreach.json (schema in engine/outreach_render.py);
   `outreach_render.py` writes output/Outreach.md.
10. **Site:** `build.py` (jobs at the best 50 companies + the 15 picks) -> `enrich_site.py` (places, logos;
    look at any new logo before publishing) -> `site.py`. Preview people/<slug>/site/ locally.
11. **Publish** only if the person wants a link: publish_files from people/<slug>/site (mode replace).
12. **Report:** the 15 picks with one line each, CV folder, what was spent.
