# Phase 5 Acceptance Evidence — Hardening and Release Preparation

- **Date:** 2026-12-25 (local staging/backup/restore/rollback drill executed 2026-12-26)
- **Status:** Locally verified for Phase 5 hardening slice — tests, local Compose staging deployment, backup/restore drill, and rollback/roll-forward drill passed. External production sign-off remains environment-specific.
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

Performance sanity (synthetic 50-page text-layer PDF):

```text
host (Windows Python 3.14 + PyMuPDF native):    status=processed pages=50 blocks=50 elapsed_ms=67 processing_ms=67
container (Python 3.12 target runtime image):   status=processed pages=50 blocks=50 elapsed_ms=279
```

## Local staging, backup/restore, and rollback drill (2026-12-26)

Executed locally with Docker Compose using the target runtime image `careerpilot-ai:phase5-local`
(`api`, `worker`, `db` PostgreSQL 16, `redis` Redis 7; project `cp5stage`), all four containers healthy.

**Staging smoke (HTTP against running API + worker):**

```text
health= 200 phase=phase-4-product-workflow
ready= 200 {'status': 'ready', 'database': True, 'redis': True}
cv_status= processed run= succeeded claims_proposed= 8
pending_claims= 8
profile_name_set= True skills= 3 experiences= 1
job_matched= 2 job_gaps= 1
cover_letter_chars= 488 citations= 5 gap_terms= ['Kubernetes']
index_has_jobs= True index_has_tracker= True
```

**Log privacy check:** a synthetic CV containing marker `MONITOR_MARKER_XYZ` was
uploaded and processed; `monitor_log_leaks=0` and `job_finished_present=True`
in container logs.

**Backup / restore drill:**

```text
pg_dump DB backup:        60097 bytes
storage tar backup:       844 bytes
restore target DB:        careerpilot_restore (fresh)
table counts (primary == restored):
  users=1, candidate_profiles=1, documents=1, profile_claims=8,
  job_descriptions=1, job_applications=1
restored document key:    7d/eff08f951b3c4747a1b93dfbdd95300a.docx
restored file exists:     True (1710 bytes)
```

The restored database and extracted storage were mounted into a one-off API
container and verified end-to-end:

```text
restore_login= 200
restore_profile_name_set= True skills= 3 experiences= 1
restore_documents= 1 status= processed
restore_jobs= 1 restore_applications= 1
```

**Rollback drill:** built the previous known-good image from commit `46b7c4a`
(`careerpilot-ai:phase4-prev`), stopped the Phase 5 API/worker, started the
previous image against the same database and storage volume:

```text
rollback_health=ok phase=phase-4-product-workflow ready=ready
account_export_endpoint=False   # expected on previous version
```

Then rolled forward to `careerpilot-ai:phase5-local` and verified data was intact:

```text
rollforward_health=ok phase=phase-4-product-workflow ready=ready
account_export_endpoint=True
login_after_rollforward= 200
profile_name_set= True
account_export_status= 200 export_schema= careerpilot-account-export-v1
```

## Phase 5 exit criteria mapping

| Criterion | Status | Evidence / gap |
|---|---|---|
| Security checklist cleared or residual risks explicitly accepted | Partial | Implemented controls verified; residual risks listed in `docs/phase-5/security-checklist.md` require owner acceptance (CSRF token, HTTPS/Secure defaults, password recovery, malware scanning, encryption-at-rest, rate limit fail-open, external production controls). |
| Restore/delete drills pass; no CV text in logs | Verified locally | Automated delete/purge tests pass; local backup restored into fresh DB and verified via API; synthetic CV marker absent from container logs. Off-host/production drill still requires target infrastructure. |
| OCR job worst-case terminates within limits | Verified locally (bounded) | Phase 2 worker timeout/retry/stale tests pass; synthetic 50-page PDF processed in 279 ms in container. Scanned OCR worst-case timing on production hardware should be measured before launch. |
| Staging deployment and rollback verified | Verified locally | Local Compose staging healthy, rollback to `46b7c4a` image and roll-forward with DB/storage preservation verified. External production/staging deployment remains an environment-specific sign-off. |

## Remaining open items before production launch

1. Execute backup/restore drill and staging deployment/rollback in the target environment and record actual outputs.
2. Decide/accept residual security risks (CSRF token, HTTPS/cookie flags, email verification/password reset, malware scanning, encryption-at-rest).
3. Add production edge controls (TLS/HSTS, WAF/rate limit, secret manager) and review PyMuPDF licence for commercial distribution.
4. Run OCR worst-case performance/load tests on target hardware and define alert thresholds.
