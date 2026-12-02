# DevOps Jobs — iPhone app

A free iPhone app (installable web app) listing **DevOps / SRE / Cloud / Platform** jobs that need
**0–2 years** of experience, in **India, remote, and abroad**, ranked by how well they match the
skills on my resume.

## How it works

```
GitHub Actions (every 2h) ──► scripts/fetch_jobs.py ──► docs/jobs.json ──► GitHub Pages ──► iPhone home-screen app
```

**Sources:** LinkedIn (public guest job search), Instahyre, 40+ Indian startup careers pages (Swiggy, Freshworks, Paytm, Meesho, Zeta, PocketFM, Hevo, Sarvam, InMobi, Truecaller…), Remotive, RemoteOK, Jobicy, Arbeitnow, Himalayas,
company careers boards on Greenhouse / Lever / Ashby (Zeta, Zscaler, Okta, MongoDB, Databricks,
GitLab, Paytm, Meesho, Groww, …), and optionally Adzuna (needs a free key, adds lots of India jobs).

**Filters:**
- Title must be DevOps / SRE / Cloud / Platform / Infra / Release / Kubernetes / MLOps.
- Drops Senior, Lead, Staff, Principal, Manager, Architect and Intern titles.
- Reads the description for "X+ years" phrases and drops anything that needs more than 2 years.
- Drops non-English postings and anything older than 30 days.

**Match %** = how many of my resume skills appear in the posting.

## Install on iPhone

1. Open the GitHub Pages URL in **Safari**.
2. Tap **Share** → **Add to Home Screen** → **Add**.
3. Open it from the home screen. It runs full-screen like a normal app.

## Add Adzuna for more India jobs (optional, free)

1. Sign up at https://developer.adzuna.com to get an App ID and App Key.
2. Go to repo **Settings → Secrets and variables → Actions** and add `ADZUNA_APP_ID` and `ADZUNA_APP_KEY`.
3. Go to **Actions → Update jobs → Run workflow**.

## Tuning

Edit `scripts/fetch_jobs.py`:
- `MAX_YEARS`, `MAX_AGE_DAYS`: the experience and age cut-offs.
- `TITLE_INCLUDE`, `TITLE_EXCLUDE`: which job titles count.
- `GREENHOUSE`, `LEVER`, `ASHBY`: company boards to scan. Add a company's board name to include it.
- `SKILLS`: what counts toward the match score.

Run locally: `python3 scripts/fetch_jobs.py`, then `cd docs && python3 -m http.server`.
