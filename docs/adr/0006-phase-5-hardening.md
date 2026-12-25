# ADR-0006 — Phase 5 hardening: rate limiting, privacy operations, retention, and runbook

- **Date:** 2026-12-25
- **Status:** Accepted for Phase 5 implementation
- **Related:** `docs/adr/0002-phase-2-ingestion-defaults.md`, `docs/phase-5/security-checklist.md`, `docs/phase-5/runbook.md`

## Decisions

1. **Redis-backed fixed-window rate limiting.**
   Auth (`register`/`login`), document uploads, and JD uploads are rate-limited
   per client IP using counters under the configured queue prefix. Counters fail
   open if Redis is unavailable (availability over strictness); limits are
   configurable via `AUTH_RATE_LIMIT_PER_MINUTE` (default 30) and
   `UPLOAD_RATE_LIMIT_PER_MINUTE` (default 60). Exceeding a limit returns
   `429 RATE_LIMITED`.

2. **Account privacy operations.**
   `GET /api/v1/account/export` returns the owner's profile, claims, document
   metadata, jobs, and applications as `careerpilot-account-export-v1` (binary
   files are not embedded). `POST /api/v1/account/delete` requires the current
   password, hard-deletes the user and all cascaded owned data, records
   `user.deleted`, removes stored document objects after the DB commit, and
   clears the session cookie.

3. **Retention purge CLI.**
   `python -m ingestion.retention` purges documents older than
   `RETENTION_DAYS` (default 365, with `--days` override and `--dry-run`). It
   detaches document-derived claims, deletes rows/stored files, and records
   `document.retention_purged` using metadata only. Scheduling is a deployment
   responsibility (cron/systemd/Compose job) documented in the runbook.

4. **Runbook and drill documentation.**
   Deployment, configuration, health checks, backup/restore drill, retention
   scheduling, rollback, and residual security risks are documented in
   `docs/phase-5/`; the security checklist separates implemented controls from
   residual risks requiring explicit acceptance.

## Consequences and residual risks

- Rate limiting is fixed-window per IP (not per-account) and Redis fail-open is
  intentional for an MVP; a WAF/API gateway remains the production edge control.
- CSRF tokens, email verification, password reset, malware scanning, and
  encryption-at-rest beyond filesystem permissions remain residual risks for the
  deployment owner to accept or fund in a later hardening iteration.
- Backup/restore and external staging rollback must be executed in the target
  environment; scripts/runbook are provided but local disposable-stack checks
  are not a substitute for staging verification.
