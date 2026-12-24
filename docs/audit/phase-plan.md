# Phase 0 Staged Delivery Plan — CareerPilot AI

- **Audit date:** 2026-12-25
- **Status:** Phase 0 audit complete; **Phase 1 is gated on explicit user approval**
- **Related documents:** `repository-audit.md`, `ocr-reuse-assessment.md`, `architecture-recommendation.md`

## 1. Phase delivery rules

1. **One phase at a time.** Do not start a phase before the user approves the previous phase's deliverables.
2. **Evidence-based acceptance.** Each phase ends with tests/checks whose actual output is reported; unresolved gaps are stated, not hidden.
3. **Read-only source/repository discipline.** Never modify the original Lumera folder, its inputs, or its tests. Never copy Lumera business/sample data into CareerPilot. Never commit CareerPilot work to the parent `C:\Users\User` (`Agentic-App`) repository.
4. **Privacy discipline.** Do not commit the candidate CV, cover letter, contact details, or other PII. Synthetic fixtures are the default; a local user-approved sample may be used only for manual acceptance outside Git.
5. **No-guess product rule.** OCR/parsed values are `pending` until reviewed; unreadable files are refused; OCR is never labelled externally `verified`.
6. **Commit and publish gate.** After a phase's deliverables pass acceptance, create a focused Git commit in `careerpilot-ai` and push to the CareerPilot GitHub remote. At audit time no CareerPilot GitHub remote exists and `gh` is not installed, so GitHub publication requires the user to supply a repository/remote and authenticate. Until then, only local commits are possible.

## 2. Phase overview

| Phase | Goal | Primary deliverables | Exit gate |
|---|---|---|---|
| **0** | Audit and decision pack | Four `docs/audit/*.md` documents; test evidence; CV discrepancy audit | User approves Phase 0 and answers required questions |
| **1** | Foundation + OCR reuse spike | Repo skeleton, Docker Compose, CI, vendored Lumera snapshot + manifest, `DocumentProcessor` contract + DOCX/PDF/image adapters, synthetic adapter tests | Target container passes OCR/adapter tests; structures/refusals verified; no Lumera data |
| **2** | Secure ingestion + evidence store | Upload/storage, async queue/worker, PostgreSQL schema/migrations, pages/blocks/claims persistence, deletion flow, API/UI upload status | End-to-end upload-to-evidence works for supported formats; failures/refusals handled; no PII logs |
| **3** | CV extraction + human review | Deterministic CV extractor -> claims; review API/UI; accept/edit/reject; profile entities; provenance display; manual entry | User can review every claim with source evidence; only reviewed values become canonical profile |
| **4** | Product workflow MVP (scope to confirm) | Approved CareerPilot workflows (e.g. profile export/editing, job-description evidence matching and/or cover-letter drafting) | Each workflow grounded in reviewed profile evidence; no invented facts; approved acceptance scenarios pass |
| **5** | Hardening + release preparation | Security/privacy review, retention/delete, backups/restore, limits/timeouts, observability, load/performance checks, deployment runbook | Restore/delete drills pass; resource limits/timeouts verified; staging deployment approved |
| **6** | Optional AI enhancement | Evidence-grounded LLM suggestions/extraction only if needed after deterministic baseline; offline eval suite | Measured improvement over baseline without privacy regression or ungrounded claims |

## 3. Detailed phase plan

### Phase 0 — Audit and decision pack (current)

**Completed deliverables**

- `docs/audit/repository-audit.md`: workspace, Lumera source audit, verified test result, artifact inspection, documentation discrepancies, CV audit.
- `docs/audit/ocr-reuse-assessment.md`: actual OCR architecture, test limits, reuse classification, Lumera-specific exclusions, proposed adapter contract.
- `docs/audit/architecture-recommendation.md`: modular monolith + worker proposal, OCR boundary, data model, security, CI, alternatives.
- `docs/audit/phase-plan.md`: this plan, risks, missing information.

**Verified during Phase 0**

- Authoritative OCR suite: `114 passed in 23.32s` on Windows/Python 3.14.6 using the repository's tests unchanged.
- Existing artifacts: 6 read / 0 refused / 939 facts + 6 summaries in `work/shallows-facts.csv`; adaptive OCR evaluation 3 read/2 refused on five test images; no ground truth, no accuracy claim.
- Latest candidate CV differs from the initial reference on Homayoun date, PhD status, an additional IAU Tehran North Branch role, IELTS wording, and unstated residence; not made canonical.

**Exit gate**

- User approves the audit findings and architecture direction.
- User resolves CV discrepancies and answers the decisions in Section 5.
- GitHub remote/auth path is supplied for publication.

### Phase 1 — Foundation and OCR reuse spike

**Tasks**

- Initialise the application repository layout and dependencies; choose Python target already validated in a container (proposed Python 3.12 Docker image alongside current host discrepancy; gate on actual container test).
- Docker Compose skeleton for API, worker, PostgreSQL, Redis, and storage backend (local volume/MinIO).
- Copy `work/shallows-ingest` source/tests **unchanged** (no data/reports/diagnostics) into `vendor/lumera/shallows-ingest/` with `MANIFEST.sha256` (per-file hashes, source path, date, attribution) and licence decision recorded in an ADR.
- Implement the proposed `DocumentProcessor` contract and result dataclasses in `packages/ocr_adapter`.
- Implement:
  - text-layer PDF extraction + page/block evidence;
  - DOCX native paragraph/table extraction;
  - PDF image-only page render + OCR using reused Lumera preprocess/gates;
  - image OCR using reused Lumera preprocess/gates;
  - explicit `REFUSED` mapping for unsupported/corrupt/encrypted/empty files.
- Adapter tests: synthetic DOCX, born-digital PDF, scanned/synthetic image, corrupt file, unsupported file, fake OCR engine; plus real Tesseract smoke test in the target container.
- Run unchanged vendored Lumera tests in CI; document expected skip of the two `test_integration.py` tests if their `data/` is absent.

**Exit criteria**

- Container build/test succeeds on the chosen target runtime with Tesseract available (or documents exact limitation and fallback).
- Every adapter result carries SHA-256, MIME, page/block provenance, status, warnings/error codes; no fabricated confidence.
- DOCX and PDF text-layer requests produce structured pages/blocks; unreadable and unsupported inputs return `REFUSED` without exceptions or guessed claims.
- No Lumera `data/`, outputs, reports, diagnostics, or PII are present in Git.

### Phase 2 — Secure ingestion and evidence store

**Tasks**

- PostgreSQL schema/migrations for `users`, `candidate_profiles`, `documents`, `processing_runs`, `document_pages`, `document_blocks`, `profile_claims` (claim review can land in Phase 3), `audit_events` as approved.
- Upload API + minimal UI progress view: auth/session, MIME/extension/size validation, filename sanitisation, private object storage, hash dedupe warning if desired.
- Redis queue + worker job lifecycle: enqueue, claim, retry limit, timeout/resource limits, failure/refusal status, idempotent processing by `(document_id, pipeline_version)`.
- Persistence of structured processing output; immutable evidence blocks; document deletion flow (object + DB cascade policy).
- Structured logs/metrics with no CV text; ownership checks in every endpoint.

**Exit criteria**

- A synthetic upload flows from API to object store to worker to DB pages/blocks with observable status transitions.
- Worker restart/retry does not duplicate claims; dead-letter/failed state visible.
- Corrupt/unsupported/oversized inputs refuse/fail cleanly without hanging the worker.
- Ownership isolation test proves another user cannot read/delete the document.
- Delete flow removes original and evidence per approved retention policy.

### Phase 3 — CV extraction and human review

**Tasks**

- Deterministic CV extractor on top of page/block evidence: section detection (experience, education, skills, projects, certifications), contact fields, date-range parser preserving raw strings and precision, organisation/title/degree heuristics.
- Persist proposed claims with field path, raw/normalised value, method, extractor version, confidence (where meaningful), and evidence block link.
- Review workflow/UI: side-by-side evidence, accept/edit/reject, merge/split if needed, manual add; review queue filters.
- Canonical profile tables (`experiences`, `educations`, `skills`, optional sections per approved scope) populated only from accepted/edited claims or explicit manual entry.
- Date semantics: support year/year-month ranges, `Present`, ambiguous dates flagged; no day/month fabrication.
- Manual acceptance on a user-approved local CV outside Git (DOCX and latest PDF) to inspect extraction quality; automated tests use synthetic CVs only.

**Exit criteria**

- Every canonical row traces to a reviewed claim and evidence block, or is marked manual.
- Pending/rejected claims never appear in canonical profile/API responses as confirmed facts.
- Test CV fixtures (DOCX/PDF text layer/scanned image) extract expected sections within agreed acceptance checks; low-confidence or unreadable inputs remain reviewable/refused with clear reasons.
- Real CV manual acceptance notes are recorded without committing PII.
- CV discrepancies from Phase 0 are resolved in the seeded/reviewed data, not silently guessed.

### Phase 4 — Product workflow MVP (scope gate required)

Only start after the user defines which CareerPilot job-to-be-done is in MVP. Candidate examples (not yet approved):

- **Profile workflow:** profile view/edit, export (e.g. reviewed JSON/PDF), multiple profile versions.
- **Job-description workflow:** paste/upload a job description; deterministic keywords/requirements mapping to reviewed profile evidence; show gaps/strengths with citations; no invented experience.
- **Application workflow:** application tracker and/or cover-letter drafting grounded strictly in reviewed profile evidence. Generated text must not introduce new employers, dates, degrees, or skills; every factual statement maps to profile evidence or is marked as a suggestion for the user to confirm.

**Exit criteria**

- A written scope/UX spec, test scenarios, and non-goals are approved before coding.
- Acceptance scenarios demonstrate grounded outputs and refusal when evidence is absent.
- If generative AI is part of this phase, safety/grounding tests and privacy controls are in place (otherwise defer AI features to Phase 6).

### Phase 5 — Hardening and release preparation

**Tasks**

- Security/privacy review: auth, authorization/IDOR tests, upload malware/archive/PDF edge cases, secret management, encryption at rest/in transit, dependency/licence review.
- Retention/deletion and export: user delete/download; backup/restore drill; retention job.
- Worker hardening: CPU/memory limits, per-file page/image caps, queue concurrency, timeout kill path, graceful shutdown, idempotency verification.
- Observability: dashboards/alerts for queue lag, failure/refusal rates, duration; log scrubbing check.
- Performance checks on synthetic worst cases (many pages, high resolution, adaptive OCR); record actual measured timings, not guessed claims.
- Deployment runbook/rollback for the approved target environment; accessibility/basic UI checks.

**Exit criteria**

- Security checklist cleared or residual risks explicitly accepted by user.
- Restore/delete drills pass; no CV text appears in logs.
- OCR job worst-case test terminates with clear refusal/timeout within configured limits.
- Staging deployment and rollback verified.

### Phase 6 — Optional AI enhancement (only if needed)

**Tasks**

- Evaluate deterministic baseline per field on a consented/synthetic dataset before adding any LLM.
- If justified, add narrow LLM use cases with strict schema, evidence-block citations, provider abstraction, redaction/config flag, and human review; no direct DB writes.
- Offline evaluation: per-field precision/recall, unsupported-claim rate, latency/cost, prompt-injection tests on document text; compare against baseline.
- Keep local-only/offline option working.

**Exit criteria**

- Measurable improvement agreed before rollout; no regression in groundedness; privacy approval; feature can be disabled without breaking ingestion.

## 4. Test and evaluation strategy

| Area | Phase | Approach | Limit to state honestly |
|---|---|---|---|
| Vendored Lumera tests | 1 | Run unchanged source tests in CI/container | 2 integration tests skip without Lumera `data/`; do not import data to force pass |
| Adapter contract | 1 | Synthetic DOCX/PDF/image/corrupt/unsupported fixtures + fake OCR; live Tesseract smoke in container | No accuracy claim from smoke tests |
| DB/API/worker | 2–3 | Integration tests on disposable Postgres/Redis; idempotency/retry/ownership tests | Synthetic files only in CI |
| Extraction/review | 3 | Field-level assertions on synthetic CV fixtures; state-transition tests; manual check of user-approved local CV | Manual inspection is not a quantified benchmark |
| Product grounding | 4 | Acceptance scenarios with evidence-required checks; negative/absent-evidence cases | LLM nondeterminism requires deterministic assertions/guards |
| Non-functional | 5 | Timeout/resource/load, deletion/restore, log scrubbing, security checks | Timing depends on hardware; report environment with numbers |
| AI evaluation (optional) | 6 | Ground-truth eval set (consented/synthetic), field metrics, regression vs baseline | Never reuse Lumera diagnostic outputs as CV ground truth |

## 5. Risks, limitations, and missing information

### 5.1 Risk register

| # | Risk / gap | Impact | Mitigation / decision |
|---|---|---|---|
| 1 | OCR output can be wrong even when "readable" (test images still contain wrong tokens) | Wrong profile claims | Confidence/review gates, immutable evidence, mandatory human acceptance, never auto-`verified` |
| 2 | No DOCX support in Lumera, while actual CV assets include DOCX | Cannot ingest real files if assumed supported | Build new DOCX parser in Phase 1; explicitly refuse image-only DOCX unless converter approved |
| 3 | Authoritative Lumera copy has no `.git` and no Licence file | Non-reproducible vendoring; redistribution risk | Create SHA-256 manifest; confirm ownership/licence before vendoring/publishing; review dependency licences |
| 4 | Existing integration tests use `FakeOcr`; no live OCR/accuracy evaluation | False confidence in test pass | Add container smoke tests and honest acceptance criteria; no accuracy percentages without ground truth |
| 5 | Target environment (Ubuntu/Python 3.12/Tesseract) unverified; host used Python 3.14.6/EasyOCR and no Tesseract | Deployment surprises, runtime/CPU cost | Verify pinned Docker image in Phase 1; pin Python version in CI; document actual evidence |
| 6 | Adaptive OCR can be ~9.6× slower on hard images (reported 758.9 s for 5 images) and EasyOCR CPU is slow | Timeouts, poor UX, worker saturation | Async queue, limits/timeouts, text-layer/DOCX fast path, resource caps, performance tests |
| 7 | Lumera top-level package names `core`/`extractors` collide easily with app modules | Import breakdown/maintenance bugs | Namespaced CareerPilot packages; adapter-only vendor import inside worker; import-isolation test |
| 8 | CV discrepancies and overlapping dates in source | Incorrect canonical profile | User confirmation; store raw + parsed precision; keep pending claims separate from canonical rows |
| 9 | PII exposure in logs/storage/repo/LLM requests | Privacy harm | No CV/PII in Git/logs; private encrypted storage; local OCR; access controls; LLM opt-in/minimisation/redaction |
| 10 | Language/handwriting/stylised-font limitations; Latin/digits-only heuristics | Refusals or misreads on Persian/handwritten CVs | State supported scope; refuse/manual-entry path; only add language model after requirements/approval |
| 11 | Lumera scenario data could leak into CareerPilot via copies/tests | Business/privacy contamination | Strict exclusion list; synthetic tests; verify repo before commits |
| 12 | GitHub publish blocked: no CareerPilot remote, `gh` unavailable, no configured remote | Phase work not published as requested | Local commit in `careerpilot-ai`; user supplies remote URL/authentication; never use parent repo |
| 13 | Missing product requirements: hosting, auth, languages, workflow scope, LLM policy, retention | Rework or overbuilding | Resolve decisions in 5.2 before/in relevant phases |
| 14 | Malicious/malformed uploads or expensive images/PDFs | Worker/API denial of service | Size/page/image caps, MIME checks, isolated non-root worker, timeouts, archive/encryption refusal, optional malware scan |
| 15 | Third-party licence constraints (e.g. PyMuPDF AGPL/commercial) | Legal/commercial blocker | Review dependency licences with legal input before distribution/deployment |

### 5.2 Missing information / user decisions required

1. **Approval:** approve Phase 0 and authorise Phase 1 to begin.
2. **CV truth:** confirm canonical CV version and resolve the discrepancies:
   - Homayoun Paper: `2025 - Dec 2026` in PDF vs `2025 - May 2026` in reference — which is correct?
   - PhD: KIAU `2023 - Present` vs reference `2023 - 2026` — current candidate or completed?
   - IAU Tehran North Branch Researcher `2016 - 2019` — include in canonical profile or not?
   - IELTS: exact PDF wording `Overall scores of 6 or B2` vs normalised `6.0` — what value should be stored?
   - Residence: CV does not explicitly state it — confirm desired canonical location.
   - Clarify whether overlapping roles (PhD + Azad researcher + Arkaro + Homayoun) are concurrent/part-time or if any dates need correction.
3. **Product scope:** what are the must-have workflows for the first CareerPilot release (CV ingestion/profile review only, or also job matching, cover letters, application tracking)?
4. **Language/locale:** English-only CVs initially, or must Persian/Jalali and Persian-language documents be supported? Current OCR does not support them.
5. **Stack preference:** approve FastAPI + Next.js + PostgreSQL + Redis + object storage, or prefer Django/another stack.
6. **Auth/deployment:** single-user local app vs multi-user hosted service; hosting environment; auth provider; domain.
7. **Privacy/retention:** data retention/deletion, whether approved for using the real CV as a private local acceptance sample, encryption/backup expectations.
8. **AI policy:** are LLM features planned, and if so which provider/local model, data-sharing rules, budget?
9. **Licence/permission:** confirm rights to vendor and publish Lumera-derived code and dependency licence choices.
10. **GitHub publishing:** provide the CareerPilot repository remote URL and authentication path (or install/authenticate `gh`); current repo name `masoudshahrian/careerpilot-ai` was checked and does not exist.

## 6. Phase 0 closure

Phase 0 stops after delivering the four audit documents. No application code, package installation, database, or vendor copy has been created. Phase 1 work should begin only after the user approves Phase 0 and resolves the blocking decisions above.
