# CareerPilot AI

Phase 0 audit (completed and approved) is in `docs/audit/`. Phase 1 adds the repository foundation and an evidence-bearing OCR adapter around a pinned snapshot of the Lumera OCR code. Phase 2 adds secure document ingestion: PostgreSQL schema/migrations, local auth/sessions, private local object storage, upload/progress API with a minimal progress UI, Redis wakeup queue + isolated worker lifecycle, structured page/block evidence persistence, audit events, ownership checks, and hard-delete flow. Phase 3 adds deterministic CV extraction and human review: evidence-linked proposed claims, accept/edit/reject/reset workflow, manual profile entries, canonical reviewed profile tables with claim provenance, and a review UI. Phase 4 adds reviewed-profile JSON export, deterministic job-description matching with evidence citations and gap reporting, server-side JD file upload (PDF/DOCX/TXT), an application tracker, and deterministic grounded cover-letter drafting with per-fact citations, plus the corresponding UI....

## Layout

```text
apps/api/                 FastAPI auth, upload/progress/delete, claim review/profile endpoints + minimal UI
apps/worker/              queue/DB worker entrypoint with isolated OCR child jobs
packages/ocr_adapter/     DocumentProcessor contract + PDF/DOCX/image/text adapters
packages/persistence/     SQLAlchemy models, auth/sessions, repository, review workflow, config
packages/ingestion/       upload validation, local storage, Redis queue, job lifecycle, runner
packages/extraction/      deterministic CV rules extractor, date parser, claim value validation
packages/matching/        deterministic job-description matching against reviewed profile evidence
packages/jobsearch/       public job-API search + CV-grounded ranking (Remotive, Jobicy, optional Adzuna)
migrations/               Alembic schema migrations
vendor/lumera/            unchanged Lumera source/tests snapshot + SHA-256 manifest
infra/                    Docker image and Compose stack (API, worker, Postgres, Redis)
docs/adr/                 architecture decisions
docs/phase-1/             Phase 1 acceptance evidence
docs/phase-2/             Phase 2 acceptance evidence
docs/phase-3/             Phase 3 acceptance evidence
docs/phase-4/             Phase 4 scope and acceptance evidence
docs/phase-5/             Phase 5 security checklist, runbook, acceptance evidence
tests/                    synthetic unit/adapter/integration tests (no real CV/PII in Git)
```

## Local tests

Host (Windows) has no PostgreSQL/Redis/Tesseract, so adapter/unit tests run locally and the real Tesseract smoke/integration tests run in the target container/CI:

```powershell
py -3.14 -X utf8 -m pytest -q
```

Integration tests require disposable PostgreSQL (database `careerpilot_test`) and Redis and are skipped unless configured:

```powershell
$env:CAREERPILOT_TEST_DATABASE_URL = "postgresql+psycopg://careerpilot:careerpilot_dev_only@localhost:5432/careerpilot_test"
$env:CAREERPILOT_TEST_REDIS_URL = "redis://localhost:6379/0"
alembic upgrade head
python -m pytest -q tests/test_phase2_integration.py tests/test_phase3_integration.py tests/test_phase4_integration.py
```

Real Tesseract smoke test is gated by environment variable and runs in the target container/CI:

```powershell
$env:CAREERPILOT_OCR_SMOKE = "1"
python -m pytest -q tests/test_ocr_smoke.py
```

## Target container / Compose

```bash
docker compose -f infra/docker-compose.yml config
docker compose -f infra/docker-compose.yml up -d --build
# API: http://localhost:8000/  (minimal UI), /health, /ready, /docs
# Upload example after registering/logging in via the UI or API:
#   POST /api/v1/documents (multipart file + document_type)
#   GET  /api/v1/documents
#   GET  /api/v1/documents/{id}         (owned evidence pages/blocks)
#   GET  /api/v1/documents/{id}/status  (progress polling)
#   DELETE /api/v1/documents/{id}       (hard delete original + evidence)
#   GET  /api/v1/claims?status=pending  (review queue; filters: status/section/document_id)
#   POST /api/v1/claims/{id}/{accept,edit,reject,reset}
#   POST /api/v1/claims/accept-all    (single final approval: accept all pending claims)
#   GET  /api/v1/profile                (reviewed canonical profile only)
#   GET  /api/v1/profile/export         (download reviewed canonical JSON)
#   POST /api/v1/profile/claims         (explicit manual entry)
#   POST /api/v1/jobs                   (paste/select JD -> deterministic evidence-cited analysis; optional location/source/source_url)
#   POST /api/v1/jobs/search            (job title + reviewed profile -> public job APIs; results can be saved/selected as jobs)
#   POST /api/v1/jobs/search-auto       (queries derived from reviewed profile -> ranked public listings; auto-match)
#   POST /api/v1/jobs/upload            (PDF/DOCX/TXT JD file -> extracted text + analysis)
#   GET  /api/v1/jobs, GET /api/v1/jobs/{id}, POST /api/v1/jobs/{id}/analyze, DELETE /api/v1/jobs/{id}
#   POST /api/v1/applications           (tracked application, optional linked job)
#   GET  /api/v1/applications, GET/PATCH/DELETE /api/v1/applications/{id}
#   POST /api/v1/applications/{id}/cover-letter  (deterministic grounded letter + citations)
#   GET  /api/v1/account/export         (portable owner data export)
#   POST /api/v1/account/delete         (password-confirmed hard account delete)
#   python -m ingestion.retention       (retention purge CLI; honors RETENTION_DAYS)
```

Phase 4 job matching compares a pasted or uploaded job description against only
the reviewed canonical profile and returns cited matched terms plus gaps. The
"Find jobs online" flow queries public job APIs (Remotive, Jobicy, RemoteOK,
Arbeitnow, Working Nomads, Himalayas, We Work Remotely, and JobTech Dev by
default; Adzuna when `ADZUNA_APP_ID`/`ADZUNA_APP_KEY` are configured and JSearch
/ Google for Jobs when `RAPIDAPI_KEY` is configured) using the job title or
queries derived from the reviewed profile (headline, skills, experience
titles), then ranks listings against only the reviewed profile; CV/PII content
is never sent to job APIs. Auto-match returns up to 50 relevant listings with
per-provider stats. It is deterministic term matching over an English/Persian
skill lexicon and requirement tokens, not a semantic fit score. The application
tracker stores status/applied date/notes, and cover letters are grounded
templates using only reviewed profile facts and matched terms (gap terms are
never claimed). See `docs/adr/0004-phase-4-job-matching.md`,
`docs/adr/0005-phase-4-tracker-and-cover-letter.md`,
`docs/adr/0007-phase-4-web-job-search.md`, and `docs/phase-4/scope.md`.

Container tests:

```bash
docker run --rm -e CAREERPILOT_OCR_SMOKE=1 careerpilot-ai:phase3 python -m pytest -q
docker run --rm -w /app/vendor/lumera/shallows-ingest careerpilot-ai:phase3 python -m pytest -q -p no:cacheprovider
```

Phase 5 hardening adds Redis-backed auth/upload rate limits, account
export/delete privacy operations, a retention purge CLI, and the deployment
runbook/security checklist in `docs/phase-5/`. See
`docs/adr/0006-phase-5-hardening.md` for residual risks that require owner
acceptance before production launch.

`CAREERPILOT_OCR_SMOKE=1` is set in CI; set it for the smoke command if invoking manually.

## Scope and privacy

- Supported inputs: born-digital and scanned PDF, native DOCX (paragraphs/tables), plain text `.txt` (UTF-8/UTF-16/Windows-1256), and images (JPG/PNG/TIFF/BMP/WebP). Image-only DOCX is refused explicitly.
- Unsupported/corrupt/encrypted/empty files return a stable refusal/error code; nothing is guessed.
- OCR output is never auto-verified. `processed` means readable content with page/block evidence, not accuracy.
- Phase 2 temporary defaults (local auth, local private storage, hard delete, Redis hint queue) are documented in `docs/adr/0002-phase-2-ingestion-defaults.md`; they are not final product/privacy decisions.
- Phase 3 uses deterministic rules extraction only (`docs/adr/0003-phase-3-review-workflow.md`); extracted values are `pending` until a human accepts/edits them, and pending/rejected claims never appear as confirmed profile data. The extractor tolerates varied/uppercase/numbered headings, English and Persian CV headings/months/digits, dotted/numeric date formats, and unheaded date-anchored entries.
- The real candidate CV lives only in the sibling private folder outside Git; never commit CVs, contact details, or Lumera data.
- Phase 3 does not include job matching, cover letters, or LLM calls (Phases 4–6).
- Licence note: see `docs/adr/0001-vendor-lumera-snapshot.md`; public redistribution of the vendored snapshot awaits owner confirmation.
