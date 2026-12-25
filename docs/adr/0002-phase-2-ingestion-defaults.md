# ADR-0002 — Phase 2 ingestion defaults (temporary until product decisions)

- **Date:** 2026-12-25
- **Status:** Accepted as temporary Phase 2 implementation defaults; not a final product/privacy policy.
- **Context:** Phase 0 listed open product decisions (hosting/auth provider, retention, languages, full stack confirmation, licence). Phase 2 needs concrete choices to implement and test secure ingestion without pretending those decisions are final.

## Decisions (temporary defaults)

1. **Authentication:** local email/password accounts with scrypt password hashes (`hashlib.scrypt`, per-password salt) and opaque random session tokens stored only as SHA-256 hashes in `user_sessions`. The token is sent in an `HttpOnly`, `SameSite=Lax` cookie; `Secure` is controlled by `COOKIE_SECURE` for HTTPS deployments. Registration can be disabled with `ALLOW_REGISTRATION=false`. No OAuth/SSO/email verification/password reset is included.
2. **Authorization:** every document query joins through `candidate_profiles.user_id`; another user's document is reported as `404 DOCUMENT_NOT_FOUND` for read/status/delete to avoid existence disclosure. No admin/shared access exists.
3. **Storage:** private local filesystem under `STORAGE_DIR`. Storage keys are random UUID paths with the validated extension and are never derived from the original filename. Files are written to a temporary path, fsynced, chmod 0600 where supported, then atomically renamed. Original filenames are sanitized for metadata/display only.
4. **Upload validation:** extension allow-list (PDF, DOCX, TXT, PNG/JPEG/TIFF/BMP/WebP), declared MIME consistency, size cap (`MAX_UPLOAD_BYTES`, default 50 MiB), non-empty file, and content-magic validation. DOCX must be a zip containing `word/document.xml` and `[Content_Types].xml`. Corrupt files that pass magic validation are still accepted for processing and refused by the adapter with a stable error code.
5. **Durable job state:** PostgreSQL is the source of truth for runs. Redis is a wakeup queue (`RPUSH`/`BLPOP` hints); the worker also polls the database, so a lost queue message cannot lose a run. A unique constraint on `(document_id, pipeline_version)` plus row-lock claims (`FOR UPDATE SKIP LOCKED`) prevent duplicate claims and duplicate evidence.
6. **Worker execution:** each claimed run executes in a separate child process with a hard wall-clock timeout (`JOB_TIMEOUT_SECONDS`, default 120 s) and POSIX CPU/address-space limits (`JOB_MEMORY_MB`, default 1536 MiB) plus adapter file/page/pixel/XML limits. On timeout/worker error the run is retried with exponential backoff up to `WORKER_MAX_ATTEMPTS` (default 3), then marked `failed` with `metrics.dead_letter=true`. Adapter refusals are terminal (`refused`) and are not retried. Stale `running` leases older than `WORKER_STALE_SECONDS` are requeued or failed on worker startup/loop.
7. **Retention/deletion:** temporary policy is hard delete: `DELETE /api/v1/documents/{id}` removes the stored object and deletes the document row, cascading processing runs/pages/blocks and profile claims; an audit event records metadata (hash/size/status/storage key), never document text. No soft-delete/retention window/backup policy is finalized here.
8. **Observability/privacy:** worker logs are JSON with event names and IDs/status/error codes/duration/attempt counts only; document text, filenames, and exception text are not logged. Audit events store metadata only. API responses return the authenticated owner's own evidence blocks.
9. **Scope:** `profile_claims` table exists for Phase 3 but no extraction/review endpoints are implemented in Phase 2 (Phase 3 implemented extraction/review in `docs/adr/0003-phase-3-review-workflow.md`); `users`/`candidate_profiles` support only account creation and profile ownership in Phase 2.

## Consequences / open gates

- These defaults can be replaced when the product owner decides auth provider, hosting, encryption at rest, retention/backup, and whether multi-user hosting is in scope.
- Hard delete and local storage are not a substitute for the Phase 5 retention/backup/security hardening and restore/delete drills.
- Licence confirmation for public redistribution of the vendored Lumera snapshot and GitHub remote publication remain open from Phase 1.
