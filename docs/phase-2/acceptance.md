# Phase 2 Acceptance Evidence — Secure Ingestion and Evidence Store

- **Date:** 2026-12-25
- **Status:** Complete for Phase 2 scope — host tests, target container tests (including integration and real Tesseract smoke), Alembic migration checks, and a Compose API+worker smoke test passed.
- **Scope:** Phase 2 only: PostgreSQL schema/migrations, local auth/sessions, private local storage, upload/progress/delete API with minimal UI, Redis wakeup queue + isolated worker lifecycle, page/block evidence persistence, audit metadata, ownership isolation, hard-delete flow, and structured no-CV-text logs. No CV semantic extraction, claim review, job matching, or LLM calls (Phases 3–6).

## Deliverables

- **Schema and migrations:** `migrations/versions/0001_initial.py` plus SQLAlchemy models in `packages/persistence/models.py` for `users`, `user_sessions`, `candidate_profiles`, `documents`, `processing_runs`, `document_pages`, `document_blocks`, `profile_claims`, and `audit_events`, with ownership/status/constraint indexes and cascade behavior. `alembic.ini` and `migrations/env.py` are included in the target image.
- **Authentication and sessions:** `packages/persistence/auth.py` and `packages/persistence/security.py` implement email/password registration/login/logout with scrypt password hashes, SHA-256-hashed opaque session tokens, expiry, revocation, and `HttpOnly`/`SameSite=Lax` cookies (`Secure` configurable).
- **Upload validation and storage:** `packages/ingestion/validation.py` validates extension, declared MIME, document type, non-empty content, size cap, and content magic (including DOCX zip structure). `packages/ingestion/storage.py` provides private local object storage with random storage keys, temp-file + atomic replace writes, restrictive permissions where supported, and safe key resolution/deletion.
- **Queue, worker, and durable job state:** `packages/ingestion/queue.py`, `packages/ingestion/jobs.py`, `packages/ingestion/runner.py`, `packages/ingestion/service.py`, and `apps/worker/main.py` implement Redis wakeup hints backed by PostgreSQL row-locked claims (`FOR UPDATE SKIP LOCKED`), stale-lease recovery, retry/backoff, dead-letter `failed` state, isolated child-process adapter execution with wall-clock timeout and POSIX CPU/memory limits, and idempotent atomic page/block persistence with a document hash integrity check.
- **API and minimal UI:** `apps/api/main.py` provides `/health`, `/ready` (DB + Redis), `/`, `/api/v1/auth/{register,login,logout,me}`, `POST/GET /api/v1/documents`, `GET /api/v1/documents/{id}`, `GET /api/v1/documents/{id}/status`, and `DELETE /api/v1/documents/{id}`. Cross-user document access returns `404 DOCUMENT_NOT_FOUND`. The root page supports register/login, upload, progress refresh, and delete.
- **Tests and docs:** `tests/test_phase2_units.py`, `tests/test_phase2_integration.py`, `docs/adr/0002-phase-2-ingestion-defaults.md`, updated `README.md`, `infra/Dockerfile`, `infra/docker-compose.yml`, `infra/postgres-init.sql`, and `.github/workflows/ci.yml`.
- **Temporary defaults:** local auth, local private storage, hard delete, and Redis hint queue are documented as Phase 2 temporary defaults in ADR-0002; they are not presented as final product/privacy decisions.

## Verified on host

Environment: Windows, Python 3.14.6, no PostgreSQL/Redis/Tesseract installed (integration and real Tesseract smoke tests skip on host).

```text
python -m pytest -q -p no:cacheprovider
30 passed, 2 skipped in 16.09s
```

- The 2 skips are the integration module (requires PostgreSQL/Redis and FastAPI/SQLAlchemy/psycopg/redis on host) and the real-Tesseract smoke test (`CAREERPILOT_OCR_SMOKE` not set).
- `python -m compileall -q apps packages migrations tests` exited 0.
- Phase 2 unit tests alone: `7 passed`.

## Target container evidence

Target image: `careerpilot-ai:phase2` (`sha256:cad8db0b9452...`), built from `infra/Dockerfile` with Python 3.12.16, Tesseract 5.3.0, FastAPI 0.168.4, SQLAlchemy 2.1.10, Alembic 1.20.1, psycopg 3.3.11, redis 8.2.1.

Full test suite in the target container against disposable PostgreSQL 16 and Redis 7, with real Tesseract smoke and integration tests enabled:

```text
docker run --rm --network careerpilot_default \
  -e CAREERPILOT_OCR_SMOKE=1 \
  -e CAREERPILOT_TEST_DATABASE_URL=postgresql+psycopg://careerpilot:careerpilot_dev_only@db:5432/careerpilot_test \
  -e CAREERPILOT_TEST_REDIS_URL=redis://redis:6379/0 \
  careerpilot-ai:phase2 python -m pytest -q -p no:cacheprovider
35 passed, 1 warning in 64.96s
```

- The warning is Starlette's upstream `TestClient` deprecation notice about `httpx`; no test failed.
- The 35 passing tests include Phase 1 adapter tests, the real Tesseract smoke test, 7 Phase 2 unit tests, and 4 Phase 2 integration tests.

Unchanged vendored Lumera tests inside the target container:

```text
docker run --rm -w /app/vendor/lumera/shallows-ingest careerpilot-ai:phase2 python -m pytest -q -p no:cacheprovider
112 passed, 2 skipped in 11.60s
```

- The 2 skips remain the vendored `test_integration.py` tests whose sibling Lumera `data/` is intentionally absent.

Alembic migration check against the disposable test database:

```text
alembic downgrade base && alembic upgrade head && alembic check
No new upgrade operations detected.
```

Compose validation:

```text
docker compose -f infra/docker-compose.yml config --quiet
compose_config_exit=0
```

## Phase 2 exit criteria mapping

1. **Synthetic upload API → storage → worker → DB pages/blocks with observable status transitions**
   - Integration test uploads a synthetic two-page text-layer PDF, verifies the stored object exists under a random key, sees `uploaded` + `queued` at upload, runs `worker.main --once`, then observes `processed` + `succeeded`, `engine=native`, 2 `text_layer` pages, blocks with bboxes, and persisted `document_pages`/`document_blocks` rows.
   - Real Compose stack smoke (API + worker + PostgreSQL + Redis containers using the target image): register `201`, upload `201` (`uploaded`/`queued`), worker transition to `processed`/`succeeded`, 2 pages / 2 blocks, `text_layer` origin, delete `200`, subsequent read `404`, and storage file count `0` after delete.
2. **Worker restart/retry without duplicate claims or duplicate evidence**
   - Duplicate Redis wakeup messages and a second worker invocation after success leave `attempts=1` and the same page/block counts.
   - Stale `running` lease recovery requeues the run (`attempts=1` preserved), the next worker run succeeds with `attempts=2` and exactly one set of pages.
   - Claims use `FOR UPDATE SKIP LOCKED`; a concurrent claim test in integration verifies a second claim returns `None` while the first is held.
   - Completion is guarded by `run.status == "running"` and a unique `(document_id, pipeline_version)` run constraint.
3. **Dead-letter/failed state visible**
   - Stale lease with exhausted attempts marks the run/document `failed`, sets `metrics.dead_letter=true`, records `WORKER_TIMEOUT`, and is visible through `GET /api/v1/documents/{id}/status`.
   - Retryable worker failure schedules a backoff retry (`queued`, audit `processing.retry_scheduled`) and a later worker run succeeds; a subsequent worker run does not retry the terminal failed run.
4. **Corrupt/unsupported/oversized inputs refuse/fail cleanly without hanging the worker**
   - API rejects unsupported extension, MIME mismatch, empty file, oversized file, format/magic mismatch, and invalid document type with stable error codes (`UNSUPPORTED_FORMAT`, `MIME_MISMATCH`, `EMPTY_FILE`, `FILE_TOO_LARGE`, `FORMAT_MISMATCH`, `INVALID_DOCUMENT_TYPE`) and leaves no stored objects.
   - A corrupt PDF that passes magic validation is accepted and then terminally refused by the worker (`refused`, `UNREADABLE_FILE`, `attempts=1`, no pages/blocks) well under the 20-second test bound; a second worker run does not retry it.
   - Adapter work runs in an isolated child process with `JOB_TIMEOUT_SECONDS`, `RLIMIT_CPU`, `RLIMIT_AS`, and adapter file/page/pixel/XML limits; timeout/worker errors retry up to `WORKER_MAX_ATTEMPTS` then become visible `failed` dead-letter runs. (The timeout/error branches are covered by stale-lease and simulated worker-failure tests rather than a deliberately hanging synthetic document.)
5. **Ownership isolation**
   - Anonymous requests get `401`. A second registered user sees an empty document list, gets `404 DOCUMENT_NOT_FOUND` for the owner's detail/status/delete endpoints, and cannot remove the owner's stored blob.
   - Duplicate-hash warnings are scoped per candidate profile; the same bytes uploaded by another user do not reveal or link the first user's document.
   - Password hashes are scrypt-formatted and never contain the plaintext password; duplicate registration returns `409 EMAIL_TAKEN`; bad login returns `401 INVALID_CREDENTIALS`; logout revokes the session.
6. **Delete removes original and evidence under the temporary hard-delete policy**
   - `DELETE` removes the stored object, deletes the document row, cascades processing runs/pages/blocks/profile claims, and records `document.deleted` audit metadata (including SHA-256 and storage key) without document text.
   - After deleting all test documents, storage contains no files and remaining run/page/block/claim counts are zero.
7. **Structured worker logs and audit events exclude CV text**
   - Unit test verifies `JsonFormatter` emits only allowlisted metadata fields and drops unapproved extras.
   - Integration and Compose smoke tests assert the synthetic document marker does not appear in worker stdout/stderr or audit `before_state`/`after_state`.
   - Observed Compose worker log line (structured JSON):
     `{"ts": "...", "level": "INFO", "logger": "ingestion.service", "event": "job_finished", "document_id": "...", "run_id": "...", "status": "processed", "duration_ms": 1682, "attempts": 1, "outcome": "processed"}`
8. **Health/readiness**
   - `/health` returns `phase=phase-2-ingestion`; `/ready` verifies PostgreSQL and Redis and returns `{"status":"ready","database":true,"redis":true}`.

## Privacy and cleanup

- All Phase 2 tests use synthetic generated PDFs and synthetic account emails; no real CV or Lumera data was uploaded to the API, database, or storage.
- The approved private CV remains only at `careerpilot-ai-private/Masoud Shahrian_R.pdf` outside Git; no CV text, contact details, or binary documents are tracked.
- Disposable Compose containers, network, and volumes used for the smoke test were removed after verification (`docker compose down -v`).

## Known limits / open gates

- Phase 2 auth is a temporary local email/password implementation: no email verification, password reset, OAuth/SSO, rate limiting, or dummy-hash timing equalization; local disk storage has no encryption-at-rest or backup/restore policy; hard delete is a temporary default, not a final retention policy (see ADR-0002).
- `profile_claims` exists in the schema and cascades on document deletion; extraction/review APIs were deferred to Phase 3 and implemented there (see `docs/phase-3/acceptance.md`).
- Duplicate uploads are accepted and reported via `duplicate_of`; they are not rejected or deduplicated at the blob level in Phase 2.
- OCR accuracy is not claimed; `processed` means readable content with page/block evidence, not correctness. The real Tesseract smoke covers a generated image only.
- Pending product decisions (MVP scope, languages/Jalali, stack confirmation, auth/deployment, retention, LLM policy, licence approval) remain open.
- Public redistribution of the vendored Lumera snapshot remains gated on owner licence confirmation (ADR-0001); at the time of Phase 2 no GitHub remote was configured (the repository was later published to the user-specified remote; see `docs/phase-3/acceptance.md`).
