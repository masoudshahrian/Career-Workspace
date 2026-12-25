# CareerPilot AI

Phase 0 audit (completed and approved) is in `docs/audit/`. Phase 1 adds the repository foundation and an evidence-bearing OCR adapter around a pinned snapshot of the Lumera OCR code. Phase 2 adds secure document ingestion: PostgreSQL schema/migrations, local auth/sessions, private local object storage, upload/progress API with a minimal progress UI, Redis wakeup queue + isolated worker lifecycle, structured page/block evidence persistence, audit events, ownership checks, and hard-delete flow.

## Layout

```text
apps/api/                 FastAPI health, auth, upload/progress/delete endpoints + minimal UI
apps/worker/              queue/DB worker entrypoint with isolated OCR child jobs
packages/ocr_adapter/     DocumentProcessor contract + PDF/DOCX/image adapters
packages/persistence/     SQLAlchemy models, auth/sessions, repository, config
packages/ingestion/       upload validation, local storage, Redis queue, job lifecycle, runner
migrations/               Alembic schema migrations
vendor/lumera/            unchanged Lumera source/tests snapshot + SHA-256 manifest
infra/                    Docker image and Compose stack (API, worker, Postgres, Redis)
docs/adr/                 architecture decisions
docs/phase-1/             Phase 1 acceptance evidence
docs/phase-2/             Phase 2 acceptance evidence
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
python -m pytest -q tests/test_phase2_integration.py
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
```

Container tests:

```bash
docker run --rm -e CAREERPILOT_OCR_SMOKE=1 careerpilot-ai:phase2 python -m pytest -q
docker run --rm -w /app/vendor/lumera/shallows-ingest careerpilot-ai:phase2 python -m pytest -q -p no:cacheprovider
```

`CAREERPILOT_OCR_SMOKE=1` is set in CI; set it for the smoke command if invoking manually.

## Scope and privacy

- Supported inputs: born-digital and scanned PDF, native DOCX (paragraphs/tables), and images (JPG/PNG/TIFF/BMP/WebP). Image-only DOCX is refused explicitly.
- Unsupported/corrupt/encrypted/empty files return a stable refusal/error code; nothing is guessed.
- OCR output is never auto-verified. `processed` means readable content with page/block evidence, not accuracy.
- Phase 2 temporary defaults (local auth, local private storage, hard delete, Redis hint queue) are documented in `docs/adr/0002-phase-2-ingestion-defaults.md`; they are not final product/privacy decisions.
- The real candidate CV lives only in the sibling private folder outside Git; never commit CVs, contact details, or Lumera data.
- Phase 2 does not include CV semantic extraction, claim review, job matching, cover letters, or LLM calls (Phases 3–6).
- Licence note: see `docs/adr/0001-vendor-lumera-snapshot.md`; public redistribution of the vendored snapshot awaits owner confirmation.
