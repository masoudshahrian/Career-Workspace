# Phase 5 Acceptance Evidence — Hardening and Release Preparation

- **Date:** 2026-12-25
- **Status:** Implemented and locally verified for Phase 5 hardening slice; staging deployment/rollback and off-host backup/restore drills remain open for the target environment.
- **Scope:** Rate limiting, account export/delete privacy operations, retention purge CLI, security/operations runbook, security checklist, log/privacy verification, and performance sanity measurement. Not a claim of production readiness for residual-risk items listed below.

## Deliverables

- **Rate limiting:** `packages/ingestion/queue.py` fixed-window Redis counters used by `apps/api/main.py` on `register`, `login`, document upload, and JD upload; limits via `AUTH_RATE_LIMIT_PER_MINUTE` (default 30) and `UPLOAD_RATE_LIMIT_PER_MINUTE` (default 60); `429 RATE_LIMITED` when exceeded; fail-open if Redis is unavailable.
- **Account privacy:** `packages/persistence/account.py` + API endpoints:
  - `GET /api/v1/account/export` — `careerpilot-account-export-v1` attachment containing user, profile, claims, document metadata, jobs, applications (no binary files).
  - `POST /api/v1/account/delete` — password-confirmed hard delete, cascaded database deletion, storage cleanup after commit, `user.deleted` audit, cookie cleared.
- **Retention:** `packages/ingestion/retention.py` (`purge_expired_documents` + `python -m ingestion.retention [--days N] [--dry-run]`), with `RETENTION_DAYS` default 365; detaches derived canonical claims, deletes old documents/stored files, records metadata-only `document.retention_purged`.
- **Documentation:** `docs/adr/0006-phase-5-hardening.md`, `docs/phase-5/security-checklist.md`, `docs/phase-5/runbook.md`, `docs/phase-5/acceptance.md`, updated README/CI.
- **Tests:** `tests/test_phase5_integration.py` covers rate limiting, account export/delete (including stored-file cleanup and cascaded rows), and retention purge.

## Verified evidence

Host (Windows, Python 3.14.6):

```text
python -m pytest -q -p no:cacheprovider
44 passed, 5 skipped
```

Container (Python 3.12 runtime image layered on Phase 2 image; disposable PostgreSQL 16 + Redis 7; real Tesseract smoke enabled):

```text
docker run --rm --network cp5net \
  -e CAREERPILOT_OCR_SMOKE=1 \
  -e CAREERPILOT_TEST_DATABASE_URL=postgresql+psycopg://careerpilot:careerpilot_dev_only@cp5-pg:5432/careerpilot_test \
  -e CAREERPILOT_TEST_REDIS_URL=redis://cp5-redis:6379/0 \
  careerpilot-ai:phase5-fix python -m pytest -q -p no:cacheprovider
61 passed, 1 warning in 344.05s
```

Alembic:

```text
alembic downgrade base && alembic upgrade head && alembic check
No new upgrade operations detected.
alembic_exit=0
```

Performance sanity (synthetic 50-page text-layer PDF, host PyMuPDF native path):

```text
status=processed pages=50 blocks=50 elapsed_ms=67 processing_ms=67 size_bytes=23018
```

## Phase 5 exit criteria mapping

| Criterion | Status | Evidence / gap |
|---|---|---|
| Security checklist cleared or residual risks explicitly accepted | Partial | Implemented controls verified; residual risks listed in `docs/phase-5/security-checklist.md` require owner acceptance (CSRF token, HTTPS/Secure defaults, password recovery, malware scanning, encryption-at-rest, rate limit fail-open, staging drills). |
| Restore/delete drills pass; no CV text in logs | Partial | Delete/purge drills verified by automated integration tests on disposable stack; backup/restore steps provided in runbook, external target drill pending. Log/audit scrubbing checks remain green in test suite. |
| OCR job worst-case terminates within limits | Verified by existing Phase 2 worker timeout/retry/stale tests + synthetic 50-page performance check; full OCR worst-case timing in target deployment should be measured before launch. |
| Staging deployment and rollback verified | Open | Runbook and Compose commands provided; no external staging environment available in this workspace. |

## Remaining open items before production launch

1. Execute backup/restore drill and staging deployment/rollback in the target environment and record actual outputs.
2. Decide/accept residual security risks (CSRF token, HTTPS/cookie flags, email verification/password reset, malware scanning, encryption-at-rest).
3. Add production edge controls (TLS/HSTS, WAF/rate limit, secret manager) and review PyMuPDF licence for commercial distribution.
4. Run OCR worst-case performance/load tests on target hardware and define alert thresholds.
