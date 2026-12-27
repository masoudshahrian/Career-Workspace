# ADR-0007 — Internet job discovery using reviewed profile evidence

- **Date:** 2026-12-26
- **Status:** Accepted
- **Related:** `docs/adr/0004-phase-4-job-matching.md`

## Context

Users need to search external job listings from a job title and their CV, not
only paste a single job description. Scraping sites such as LinkedIn/Indeed is
brittle and against their terms. CareerPilot therefore uses public job APIs and
keeps ranking deterministic and grounded in the reviewed profile.

## Decisions

1. **Public providers, no scraping.**
   - Remotive (`remotive.com/api/remote-jobs`) and Jobicy
     (`jobicy.com/api/v2/remote-jobs`) are enabled without keys for remote jobs.
   - Adzuna is added when `ADZUNA_APP_ID` + `ADZUNA_APP_KEY` are configured
     (`ADZUNA_COUNTRY`, default `gb`), giving broader country-specific search
     with optional `location`.
   - Requests use a fixed timeout (`JOB_SEARCH_TIMEOUT_SECONDS`, default 12 s),
     bounded result count (`JOB_SEARCH_MAX_RESULTS`, default 20), and run the
     providers concurrently. Provider failures are reported as warnings and do
     not fail the whole search.

2. **Ranking is deterministic and profile-grounded.**
   Each listing's title/tags/description is analyzed with the existing
   deterministic matcher against the canonical reviewed profile only. Results
   are sorted by matched-term count/coverage and include matched terms, possible
   gaps, source URL, company, location, and a snippet. No pending/rejected
   claims influence ranking.

3. **API and UI.**
   `POST /api/v1/jobs/search` accepts job title, optional location and limit.
   The UI adds a "Find jobs online" form and result cards with external links,
   matched terms, and gaps. Search is rate-limited per client IP. Search
   results include the listing description and each card has a "Select this
   job" action that saves the listing as a job description (with optional
   `location`, `source`, and validated http(s) `source_url` metadata), selects
   it as the active job in the UI, renders its matching analysis, and prefills
   the application tracker link so analysis, application, and grounded cover
   letter all proceed against the selected job. Saved job cards also support
   selecting, and the selection is restored for the browser session.
   `POST /api/v1/jobs/search-auto` derives up to three queries from the
   reviewed profile (headline, experience titles, then skills to fill the
   remaining slots),
   searches providers for each query concurrently, dedupes and ranks the
   merged listings against the reviewed profile, and returns the queries used
   in the response. The Job description matching UI's "Auto-match jobs from my
   resume" action calls this endpoint, displays the ranked listings, and
   automatically saves and analyzes the top match.

4. **Privacy and compliance.**
   Only the job title/location/keywords leave the server to the job APIs; CV
   content and PII are never sent to external providers. Users are sent to the
   original listing URL to apply; CareerPilot does not auto-apply or submit data
   to job boards.

## Consequences / limits

- Free providers cover remote roles; local on-site coverage depends on
  configuring Adzuna or adding another provider.
- Coverage percentage is term coverage, not a hiring probability or semantic
  fit guarantee.
- External APIs may change or rate-limit; provider warnings are surfaced and
  the rest of the app keeps working.
