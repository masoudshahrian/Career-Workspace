# Phase 4 Acceptance Evidence — Reviewed Profile Export and Job-Description Matching

- **Date:** 2026-12-25
- **Status:** Complete for Phase 4 (profile JSON export, deterministic job-description matching, application tracker, grounded cover-letter drafting, and JD file upload)
- **Scope:** Phase 4: reviewed-profile export, job-description persistence/analysis/re-analysis/delete/file-upload, application tracker, deterministic evidence-cited matching and cover letters, ownership isolation, and minimal UI integration. No LLM features.

## Deliverables

- **Matching package:** `packages/matching/jd.py` + `packages/matching/cover_letter.py` + `packages/matching/__init__.py`
  - English/Persian skill lexicon and alias matching, stopword-filtered requirement tokens.
  - `build_profile_evidence` indexes only canonical profile fields/section rows with their claim IDs.
  - `analyze_job_description` returns matched terms with citations (`claim_id`, `field_path`, `section`, `snippet`), gaps, counts, coverage, profile row version, and pending-claim count.
  - `generate_cover_letter` builds deterministic grounded text from reviewed profile facts and matched job terms only, with per-fact citations and explicit gap terms (never claimed in the letter).
- **Online job discovery:** `packages/jobsearch/` searches public job APIs (Remotive, Jobicy, RemoteOK, Arbeitnow, Working Nomads, Himalayas, We Work Remotely, and JobTech Dev by default; optional Adzuna via `ADZUNA_APP_ID`/`ADZUNA_APP_KEY`/`ADZUNA_COUNTRY` and JSearch via `RAPIDAPI_KEY`), runs providers concurrently with timeouts/failure warnings/gzip, filters broad feeds for query relevance, dedupes listings, and ranks them deterministically against the reviewed canonical profile. `POST /api/v1/jobs/search` and `POST /api/v1/jobs/search-auto` expose it; the UI adds a "Find jobs online" form and a resume-driven "Auto-match jobs from my resume" action with external listing links, matched terms, gaps, provider stats, and job selection. Only job title/location/profile keywords leave the server; CV/PII is never sent to job APIs.
- **Persistence and migrations:**
  - `0004_phase4_jobs` / `JobDescription` (`job_descriptions`) with profile ownership, raw text, analysis JSONB, cascade delete; helpers in `packages/persistence/jobs.py`.
  - `0005_phase4_applications` / `JobApplication` (`job_applications`) with optional job link (SET NULL on job delete), status enum check, applied date, notes, grounded cover letter + evidence JSONB; helpers in `packages/persistence/applications.py`.
  - Audit events for job and application lifecycle actions (`job.*`, `application.*`) carry metadata/counts only.
- **API:** `apps/api/main.py` adds:
  - Phase 4 job matching: `GET /api/v1/profile/export`, `POST /api/v1/jobs`, `POST /api/v1/jobs/upload` (PDF/DOCX/TXT), `GET /api/v1/jobs`, `GET /api/v1/jobs/{id}`, `POST /api/v1/jobs/{id}/analyze`, `DELETE /api/v1/jobs/{id}`.
  - Tracker/cover letter: `POST/GET /api/v1/applications`, `GET/PATCH/DELETE /api/v1/applications/{id}`, `POST /api/v1/applications/{id}/cover-letter`.
  - Health reports `phase-4-product-workflow`; API version `0.4.0`.
- **UI:** `apps/api/index.html` adds profile JSON download, job-description paste form, JD file upload, saved-job matching view with citations/gaps, application tracker with status updates, and grounded cover-letter view with citations.
- **Docs/CI:** `docs/adr/0004-phase-4-job-matching.md`, `docs/adr/0005-phase-4-tracker-and-cover-letter.md`, `docs/adr/0007-phase-4-web-job-search.md`, `docs/phase-4/scope.md`, `docs/phase-4/acceptance.md`, updated `README.md`, and Phase 4 tests in the CI integration job.

## Verified evidence

Host (Windows, Python 3.14.6, no FastAPI/SQLAlchemy on host):

```text
python -m pytest -q -p no:cacheprovider
48 passed, 5 skipped
```

Container (Python 3.12 runtime image layered on Phase 2 image; disposable PostgreSQL 16 + Redis 7; real Tesseract smoke enabled):

```text
docker run --rm --network cp6net \
  -e CAREERPILOT_OCR_SMOKE=1 \
  -e CAREERPILOT_TEST_DATABASE_URL=postgresql+psycopg://careerpilot:careerpilot_dev_only@cp6-pg:5432/careerpilot_test \
  -e CAREERPILOT_TEST_REDIS_URL=redis://cp6-redis:6379/0 \
  careerpilot-ai:phase6-test python -m pytest -q -p no:cacheprovider
66 passed, 1 warning in 110.89s
```

Live online search sanity check (host, public APIs reachable):

```text
providers= ['remotive', 'jobicy'] warnings= [] total= 41 returned= 10 elapsed_ms= 4411
```

Example live result shape: title/company/location/source URL plus matched reviewed terms (e.g. Python, Docker) and possible gaps; only job title/keywords are sent to the job APIs, not CV content.

Alembic:

```text
alembic downgrade base && alembic upgrade head && alembic check
No new upgrade operations detected.
alembic_exit=0
```

JS syntax check for the updated UI: `node --check` exited 0.

## Acceptance criteria mapping

1. **Reviewed profile export** — `GET /api/v1/profile/export` returns attachment JSON with `schema_version=careerpilot-profile-v1`, canonical scalar/section rows, and excludes pending/rejected claims. Covered by Phase 4 integration test.
2. **Job-description matching with citations** — synthetic JD with Python/SQL/Docker/Kubernetes/Terraform yields matched terms citing reviewed claim IDs and gap terms for absent skills.
3. **No pending/rejected leakage** — matching indexes only the canonical profile response; pending count is reported separately.
4. **Ownership isolation** — another user gets `404 JOB_NOT_FOUND` for read/analyze/delete and sees an empty job list.
5. **Re-analysis reflects profile changes** — adding a manual Kubernetes skill and calling `POST /api/v1/jobs/{id}/analyze` moves Kubernetes from gaps to matched.
6. **Delete and audit** — deleting a job returns 200, leaves no `job_descriptions` row, and records `job.deleted` (alongside `job.created` and `job.reanalyzed`).
7. **Validation** — empty text returns `422`; whitespace-only text returns `422 INVALID_JOB_DESCRIPTION`; missing job returns `404 JOB_NOT_FOUND`.
8. **JD file upload** — TXT and DOCX uploads produce saved job descriptions with extracted text and analysis; unsupported extensions return `415`, empty files return `400 EMPTY_FILE`.
9. **Application tracker** — creates applications optionally linked to a job, fills title/company from the linked job, supports status filtering/updating, validates status enum (`422 INVALID_APPLICATION_STATUS`), and enforces ownership (`404` for other users).
10. **Grounded cover letter** — generation requires a linked job (`409 JOB_REQUIRED` otherwise), cites reviewed claim IDs, includes only matched profile facts, omits gap terms, persists the letter/evidence, and is deterministic across repeated generations.
11. **Application audit/delete** — deleting applications removes rows and records `application.created`, `application.updated`, `application.cover_letter_generated`, and `application.deleted` events without letter text in audit state.
12. **Online job search** — `POST /api/v1/jobs/search` validates/limits input, uses reviewed profile keywords only for ranking, queries public providers concurrently, dedupes listings, surfaces provider warnings, and returns external links with matched terms/gaps; unit tests cover parser mapping, ranking, dedupe, and provider failure degradation.

## Limitations / open items

- Cover letters are deterministic structured templates (not LLM prose); style customization and LLM drafting remain future work (Phase 6).
- Online job search depends on third-party public APIs (Remotive, Jobicy) and optional Adzuna config; free providers are remote-oriented, and provider availability/terms can change. Listings are link-outs; CareerPilot does not auto-apply.
- Uploaded JD files are processed synchronously in the request; OCR-heavy scanned PDFs are bounded by existing adapter/size limits but should be moved to an async job if needed at scale.
- Matching is deterministic term matching against a finite lexicon plus requirement tokens; results are not a quantified job-fit score and must not be presented as one.
- Phase 5 production hardening (auth/security/retention/backup/licence) remains open.
