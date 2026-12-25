# Phase 4 Acceptance Evidence — Reviewed Profile Export and Job-Description Matching

- **Date:** 2026-12-25
- **Status:** Complete for the selected Phase 4 MVP slice (profile JSON export + deterministic job-description matching)
- **Scope:** Phase 4 only: reviewed-profile export, job-description persistence/analysis/re-analysis/delete, ownership isolation, deterministic evidence-cited matching, and minimal UI integration. No cover letters, application tracker, or LLM features.

## Deliverables

- **Matching package:** `packages/matching/jd.py` + `packages/matching/__init__.py`
  - English/Persian skill lexicon and alias matching, stopword-filtered requirement tokens.
  - `build_profile_evidence` indexes only canonical profile fields/section rows with their claim IDs.
  - `analyze_job_description` returns matched terms with citations (`claim_id`, `field_path`, `section`, `snippet`), gaps, counts, coverage, profile row version, and pending-claim count.
- **Persistence and migration:** migration `0004_phase4_jobs` and `JobDescription` model (`job_descriptions` table with ownership FK, raw job text, analysis JSONB, timestamps, cascade delete). `packages/persistence/jobs.py` provides create/list/get/re-analyze/delete helpers and audit events (`job.created`, `job.reanalyzed`, `job.deleted`).
- **API:** `apps/api/main.py` adds `GET /api/v1/profile/export`, `POST /api/v1/jobs`, `GET /api/v1/jobs`, `GET /api/v1/jobs/{id}`, `POST /api/v1/jobs/{id}/analyze`, `DELETE /api/v1/jobs/{id}`; health reports `phase-4-product-workflow`; version `0.4.0`.
- **UI:** `apps/api/index.html` adds a reviewed-profile JSON download button and a job-description form with saved-job list, cited match/gap display, re-analyze, and delete actions.
- **Docs/CI:** `docs/adr/0004-phase-4-job-matching.md`, `docs/phase-4/scope.md`, `docs/phase-4/acceptance.md`, updated `README.md`, and Phase 4 tests added to the CI integration job.

## Verified evidence

Host (Windows, Python 3.14.6, no FastAPI/SQLAlchemy on host):

```text
python -m pytest -q -p no:cacheprovider
43 passed, 4 skipped
```

Container (Python 3.12 runtime image layered on Phase 2 image; disposable PostgreSQL 16 + Redis 7; real Tesseract smoke enabled):

```text
docker run --rm --network cp4net \
  -e CAREERPILOT_OCR_SMOKE=1 \
  -e CAREERPILOT_TEST_DATABASE_URL=postgresql+psycopg://careerpilot:careerpilot_dev_only@cp4-pg:5432/careerpilot_test \
  -e CAREERPILOT_TEST_REDIS_URL=redis://cp4-redis:6379/0 \
  careerpilot-ai:phase4-fix python -m pytest -q -p no:cacheprovider
55 passed, 1 warning in 300.35s
```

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

## Limitations / open items

- Job descriptions are pasted text; server-side JD file upload is not included in this slice.
- Matching is deterministic term matching against a finite lexicon plus requirement tokens; results are not a quantified job-fit score and must not be presented as one.
- Cover letters, application tracking, and LLM grounding remain future work (Phase 4 extension or Phase 6).
- Phase 5 production hardening (auth/security/retention/backup/licence) remains open.
