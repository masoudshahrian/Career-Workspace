# Phase 5 Security & Privacy Checklist

- **Date:** 2026-12-25
- **Scope:** CareerPilot API/worker/storage/auth flows as implemented through Phase 4 plus Phase 5 hardening.
- **Status:** Implemented controls verified by tests; residual risks listed for explicit owner acceptance.

## Implemented controls (verified)

| Area | Control | Evidence |
|---|---|---|
| Authentication | scrypt password hashes, opaque session tokens stored as SHA-256, expiry/revocation, HttpOnly/SameSite=Lax cookie | `packages/persistence/security.py`, `auth.py`; Phase 2 integration tests |
| Rate limiting | Redis fixed-window limits on register/login, document upload, and JD upload; `429 RATE_LIMITED` | `packages/ingestion/queue.py`, `apps/api/main.py`; `tests/test_phase5_integration.py` |
| Authorization / IDOR | Every document, claim, job, and application query joins through the owner's `candidate_profiles.user_id`; cross-user access returns 404 | Phase 2/3/4/5 integration tests |
| Upload validation | Extension allow-list + MIME consistency + magic-byte checks + size cap + isolated child process with CPU/memory/timeout limits | `packages/ingestion/validation.py`, `storage.py`, `service.py`, `runner.py` |
| Evidence integrity | Source SHA-256 checked against uploaded document hash; immutable page/block evidence; claim review required before canonical profile | `packages/ingestion/jobs.py`, Phase 2/3 tests |
| Privacy in logs/audit | Structured logs allowlist metadata only; audit states carry metadata/counts, not CV/JD text or notes; tests assert marker text absent | `tests/test_phase2_units.py`, Phase 2/3 integration tests |
| Account export/delete | Portable owner export; password-confirmed hard delete cascades DB data and removes stored files; session cookie cleared | `packages/persistence/account.py`; `tests/test_phase5_integration.py` |
| Retention | Configurable retention purge CLI detaches canonical claims and removes old documents/files with metadata-only audit | `packages/ingestion/retention.py`; `tests/test_phase5_integration.py` |
| Security headers | `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, root CSP | `apps/api/main.py` middleware |
| Secret handling | No secrets or `.env` in Git; config through environment variables; `.gitignore` protects local secrets | repository audit / `.gitignore` |
| Dependency licence note | Lumera source ownership confirmed by project owner (ADR-0001); PyMuPDF licence requires owner review before commercial distribution | ADR-0001 |

## Residual risks requiring explicit acceptance / future work

1. **CSRF token:** state-changing requests rely on `SameSite=Lax` cookies plus JSON/multipart content; no dedicated CSRF token is implemented yet.
2. **HTTPS / cookie `Secure`:** `COOKIE_SECURE` defaults to false for local HTTP; production must terminate TLS and set `COOKIE_SECURE=true` (no HSTS currently emitted).
3. **Account recovery:** no email verification, password reset, or MFA flow.
4. **Malware scanning:** uploads are content/magic validated and processed in a restricted child process but not scanned by antivirus.
5. **Encryption at rest:** local storage uses filesystem permissions and random keys; no application-level envelope encryption or encrypted volume management yet.
6. **Rate-limit edge:** fixed-window per-IP counters fail open if Redis is unavailable; production should add gateway/WAF rate limits.
7. **Staging / backup drills:** runbook and scripts are documented; external staging deployment/rollback and off-host backup restore must be executed in the target environment.
8. **CSP:** the minimal UI intentionally allows inline script/style for a single-file page; move to static assets/nonces before high-assurance deployment.
