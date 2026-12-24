# Phase 0 Architecture Recommendation — CareerPilot AI

- **Audit date:** 2026-12-25
- **Status:** Proposal for user approval. No CareerPilot application code, database migrations, or infrastructure have been created in Phase 0.
- **Related documents:** `repository-audit.md`, `ocr-reuse-assessment.md`, `phase-plan.md`

## 1. Scope, assumptions, and design principles

### 1.1 Proposed MVP scope (to be confirmed)

CareerPilot is proposed as a web application where a candidate can:

1. Upload career documents (at minimum CV/résumé PDF and DOCX; optionally cover letters and scanned/image CVs).
2. Have documents processed asynchronously into page/block evidence plus candidate-profile claims.
3. Review every extracted claim, correct it, or reject it; manually add missing facts.
4. Maintain an evidence-backed candidate profile that can power later career workflows.

Later workflows mentioned as possibilities — job-description analysis, fit/matching reports, cover-letter drafting, application tracking, AI career assistant — are **not assumed in Phase 1** and must be scoped separately. The existing reference CV is job-history/education data, not proof of these features.

### 1.2 Product/technical assumptions still to confirm

- Multi-user or single-user personal use? The architecture below supports multi-user with `user_id` ownership, which can be simplified for a single-user MVP without changing the data model much.
- Hosting target and whether external network/LLM calls are allowed. The OCR path itself can remain local/offline.
- Language scope: English/Latin only initially, or Persian/Jalali support? Existing OCR is Latin/digit-only; do not assume Persian.
- LLM provider/model policy, if any; this proposal keeps the MVP usable without an LLM.
- Retention/delete expectations for uploaded PII and extracted evidence.
- Frontend/backend framework preference. Defaults below are recommendations, not irreversible choices.

### 1.3 Design principles

1. **Evidence before assertions:** every extracted profile field points to an immutable document block/page (or is explicitly marked `manual`).
2. **No guessing:** unreadable/unsupported documents are refused explicitly; OCR/low-confidence fields stay pending review.
3. **Human review is the default:** `accepted_by_user` is not the same as "verified externally"; never label OCR output as verified.
4. **Deterministic extraction first, generative AI optional:** parsing, validation, storage, and number/date handling are code. If LLM assistance is added later, it proposes edits/claims only and never writes unverified facts.
5. **Privacy by default:** local OCR, least-privilege access, no CV content in logs, encrypted storage, deletion support.
6. **Modular monolith + isolated worker:** enough structure for correctness and asynchronous OCR without premature microservices.
7. **Reuse not contamination:** Lumera code is a pinned, read-only vendor dependency behind an adapter; no Lumera data/scenario logic enters CareerPilot.

## 2. Recommended architecture

### 2.1 High-level shape

A Docker-Compose-deployable modular monolith with a dedicated background worker:

```text
                         +--------------------------------------+
  Candidate browser ---> |  Web app (Next.js + TypeScript)      |
                         |  upload, review queue, profile UI    |
                         +-------------------+------------------+
                                             | HTTPS/JSON
                                             v
                         +--------------------------------------+
                         |  API service (Python / FastAPI)      |
                         |  auth, validation, CRUD, job enqueue |
                         +----------+-----------------+---------+
                                    |                 |
                     SQL            |                 | enqueue job
                                    v                 v
                         +------------------+   +------------------+
                         |  PostgreSQL      |   |  Redis queue     |
                         |  app + job state |   +--------+---------+
                         +------------------+            |
                                                         v
                         +--------------------------------------+
                         |  Worker (Python, same repo image)    |
                         |  OCR adapter -> extraction -> DB     |
                         |  no inbound HTTP; CPU/memory limits  |
                         +------------------+-------------------+
                                            |
                     +----------------------+----------------------+
                     v                                             v
          +----------------------+                     +----------------------+
          | Object storage       |                     | Vendor snapshot      |
          | originals (immut.)   |                     | vendor/lumera/...    |
          | S3/MinIO or volume   |                     | read-only, no data   |
          +----------------------+                     +----------------------+
```

Optional future module (off by default): `LLM gateway` called by API/worker through a narrow interface with redaction, logging, and schema validation.

### 2.2 Why this shape

- **Modular monolith, not microservices:** Phase 1–3 are CRUD + one CPU-heavy pipeline. Splitting into many services adds network failure modes and ops overhead without benefit. Keep clean internal packages so a later split is possible.
- **Separate worker:** OCR is slow and memory-heavy; it cannot run inside the HTTP request cycle. A worker with its own concurrency limit, timeout, and resource cap also contains crashes and prevents document size/complexity from taking down the API.
- **PostgreSQL:** transactional integrity for documents ↔ pages ↔ blocks ↔ claims ↔ profile revisions; good JSONB support for raw payloads while keeping queryable entities relational.
- **Object storage abstraction:** local filesystem/volume is fine for development; an S3-compatible store (MinIO local, managed S3 in production) avoids storing PII blobs in Postgres.
- **Redis-backed queue:** RQ/Arq/Celery are options; choose one in Phase 1. Requirement is at-least-once job delivery, idempotent processing keyed by document + pipeline version, retry limits, and a dead-letter/error state.

### 2.3 Recommended stack defaults

| Layer | Recommended default | Notes / alternatives |
|---|---|---|
| Web | Next.js + TypeScript | Good upload/review UX. A server-rendered minimal UI is acceptable for Phase 2 if speed matters. |
| API | Python + FastAPI | Pairs naturally with OCR worker and typed data models. Django + DRF/Celery is a valid alternative if built-in admin/auth is preferred; the domain/DB/worker/adapter design stays the same. |
| Worker | Python process using same domain packages | No separate language/runtime. Do not expose it publicly. |
| Database | PostgreSQL, SQLAlchemy/Alembic migrations | Pin a supported PostgreSQL version in Compose/CI; UTC timestamps. |
| Queue | Redis + one Python job library | Choose exactly one in Phase 1; keep task payload minimal (`document_id`, pipeline version). |
| Files | S3-compatible object storage abstraction; local volume dev backend | Store original uploads immutably; path/key never derived from unsanitised filename. |
| OCR reuse | `vendor/lumera/shallows-ingest` unchanged snapshot + CareerPilot adapter | See section 3. No Lumera data included. |
| Packaging | Single repo, Python packages namespaced (`careerpilot.*`) | Keep top-level `core`/`extractors` free to avoid collision with vendored Lumera modules. |
| Local runtime | Docker Compose | Host has Docker 29.7.2 / Compose v5.4.0 and Node 24.16.0; Python 3.12 was not available directly on host, so containerising the target runtime is important. |

## 3. OCR reuse inside the architecture

### 3.1 Boundary and layout

Proposed repo layout (names illustrative until approved):

```text
careerpilot-ai/
  README.md
  docs/
    audit/                          # Phase 0 (this folder)
    adr/                            # decisions after approval
  apps/
    api/                            # FastAPI app, auth, REST handlers
    worker/                         # job entry point, OCR orchestration
    web/                            # Next.js app
  packages/
    domain/                         # profile/claim models, service rules
    ocr_adapter/                    # DocumentProcessor + Lumera wrapper + DOCX/PDF/image strategies
    extraction/                     # deterministic CV parser -> claims
    persistence/                    # SQLAlchemy models/repositories/migrations
  vendor/
    lumera/
      shallows-ingest/              # unchanged source/tests snapshot (no data/reports)
      MANIFEST.sha256               # source path/date + per-file hashes
  infra/
    docker-compose.yml
    Dockerfile.api
    Dockerfile.worker
  tests/
    fixtures/                       # synthetic documents generated or authored for tests
```

### 3.2 Integration rules

1. `packages/ocr_adapter` is the **only** code allowed to import vendored Lumera modules.
2. Import `vendor/lumera/shallows-ingest` only inside the worker process path; add its path at adapter initialisation and keep CareerPilot's own code namespaced. Never create top-level `core`/`extractors` packages in CareerPilot.
3. Implement `DocumentProcessor.process(file_path, document_type) -> DocumentProcessingResult` as specified in `ocr-reuse-assessment.md`.
4. Format strategies:
   - **PDF born-digital:** extract page text and structure with PyMuPDF first; run OCR only on pages with no usable text layer. Preserve page origin (`text_layer` vs `pdf_page_ocr`).
   - **DOCX:** new CareerPilot native parser (paragraphs, headings/list styles, tables). If the DOCX contains only images, explicitly convert/render + OCR if the approved converter is available, otherwise return `REFUSED` with a clear reason. Do not pretend DOCX is supported by Lumera.
   - **Image/scanned page:** reuse Lumera `preprocess` + OCR engine + reliability gates; return page/block evidence and the best available confidence. Clearly mark confidence scope; do not fabricate per-block confidence when only whole-image/candidate confidence exists.
   - **Unsupported/corrupt/oversized:** return structured refusal; never raise raw exceptions to API.
5. Store `processing_runs.engine`, `pipeline_version`, warnings, and timings so results are traceable and re-processable.
6. Vendor snapshot must include provenance and licence confirmation. Do not include `data/`, `work/*` outputs, reports, diagnostics, or scenario docs.
7. Phase 1 must run the vendored tests unchanged (expected integration skips without Lumera data) plus new adapter tests and a target-container Tesseract smoke test.

## 4. Document processing and extraction pipeline

### 4.1 Step-by-step flow

1. **Upload request** (API): authenticate user; receive file via multipart or pre-signed upload; enforce size limit and allowed extensions/MIME; sanitise filename; stream to private storage; compute SHA-256; create `documents` row with `status=uploaded`; enqueue processing job.
2. **Worker claim:** transition document to `processing`; create `processing_runs` row. Use idempotency key `(document_id, pipeline_version)` so retries do not duplicate claims.
3. **Read/OCR:** call `DocumentProcessor.process`. Store pages and blocks exactly as returned; mark `text_origin` and optional confidence.
4. **CV extraction (new):**
   - deterministic heuristics for headings/sections, contact fields, date ranges, organisation/title lines, education entries, skills, links/projects if in scope;
   - output `profile_claims` with `field_path`, `raw_value`, optional `normalized_value`, `document_block_id`, method (`regex`, `section_parser`, `rule_v3`, later `llm`), extractor version;
   - when parsing is uncertain (ambiguous dates, missing section boundary, OCR confidence below threshold), keep the raw claim with a warning instead of dropping or guessing.
5. **Status transition:** document becomes `processed` (or `partial` if some pages failed/warnings, `refused` if nothing usable, `failed` for internal errors). Regardless, no extracted claim is canonical until user review.
6. **Review UI/API:** user sees side-by-side source evidence and proposed claim; accepts, edits, splits/merges, or rejects. Accepted/edited values are written as canonical profile entity rows with revision/audit records; original claim and block remain immutable.
7. **Manual entry:** user can add factual data without a document; stored as a claim with method `manual` and no `document_block_id`.

### 4.2 Review states and semantics

Avoid conflating different concepts in one status field:

- **Document processing:** `uploaded | processing | processed | partial | refused | failed | deleted`
- **Claim review:** `pending | accepted | edited | rejected` (edited means user supplied corrected value; keep original claim)
- **Source origin:** `text_layer | docx_native | image_ocr | pdf_page_ocr | manual`
- **External verification:** only add a separate field if an actual verification workflow is ever built; OCR/acceptance must never set `externally_verified=true`.

### 4.3 Optional LLM layer (not MVP)

If later approved:

- LLM only receives the minimum needed text (or structured evidence), never has direct DB write access.
- Output must validate against strict JSON Schema and reference evidence block IDs; unsupported fields are discarded or flagged.
- Every LLM-suggested change enters the same `pending` review queue; never auto-accept.
- Store provider/model/prompt template/schema version for audit; keep external calls behind a config flag and redact/avoid unnecessary PII.
- Offline evaluation compares LLM-assisted extraction against the deterministic baseline; do not ship if groundedness/precision regress or privacy requirements fail.

## 5. Proposed database design

### 5.1 Design goals

- Preserve original documents and OCR evidence immutably.
- Represent the current profile as reviewed rows, not as unverified auto-writes.
- Support real CV date semantics: year-only, year-month, `Present`, and ambiguous raw strings.
- Give every non-manual fact a provenance chain: canonical profile row → claim → evidence block → page → document → SHA-256.
- Allow user corrections/rejections without destroying what OCR originally produced.

### 5.2 Relationship overview

```text
users 1---1 candidate_profiles
candidate_profiles 1---* documents
documents 1---* processing_runs 1---* document_pages 1---* document_blocks
documents 1---* profile_claims
document_blocks 0---1 * profile_claims (nullable for manual claims)
candidate_profiles 1---* profile_claims 1---0..1 experiences / educations / projects / certifications
candidate_profiles 1---* skills
users 1---* audit_events
```

### 5.3 Core tables and columns

All primary keys are UUIDs; timestamps are `timestamptz` in UTC; all user-owned rows enforce ownership through `profile_id`/`user_id` in application queries.

#### `users`
- `id` UUID PK
- `email` citext/text UNIQUE NOT NULL
- `password_hash` text NULL (null if external identity provider later)
- `display_name` text NULL
- `is_active` bool default true
- `created_at`, `updated_at`

#### `candidate_profiles`
- `id` UUID PK
- `user_id` UUID UNIQUE FK → users ON DELETE CASCADE
- `full_name`, `headline`, `email`, `phone`, `location`, `summary` text NULL
- `created_at`, `updated_at`
- Optional `row_version` integer for optimistic UI edits
- Note: contact fields are PII; access always via authenticated owner scope.

#### `documents`
- `id` UUID PK
- `profile_id` UUID FK → candidate_profiles ON DELETE CASCADE
- `document_type` text CHECK in (`cv`,`cover_letter`,`other`)
- `original_filename` text NOT NULL (sanitised for display only)
- `storage_key` text NOT NULL UNIQUE
- `mime_type` text NOT NULL
- `size_bytes` bigint NOT NULL CHECK (> 0)
- `sha256` char(64) NOT NULL
- `status` text NOT NULL CHECK in (`uploaded`,`processing`,`processed`,`partial`,`refused`,`failed`,`deleted`)
- `uploaded_at`, `deleted_at`
- Index `(profile_id, uploaded_at)`; index `(profile_id, sha256)` for optional dedupe warning (not necessarily unique: user may upload a revised file with a different hash).

#### `processing_runs`
- `id` UUID PK
- `document_id` UUID FK → documents ON DELETE CASCADE
- `pipeline_version` text NOT NULL
- `engine` text NULL (e.g. `tesseract`, `easyocr`, `native`)
- `status` text CHECK in (`queued`,`running`,`succeeded`,`partial`,`refused`,`failed`)
- `error_code`, `error_message` text NULL (no embedded CV text)
- `started_at`, `finished_at`, `processing_ms` integer NULL
- `metrics` jsonb NULL (page counts, image sizes, candidate count; no raw text)
- Index `(document_id, pipeline_version)`

#### `document_pages`
- `id` UUID PK
- `document_id` UUID FK → documents ON DELETE CASCADE
- `processing_run_id` UUID FK → processing_runs ON DELETE CASCADE
- `page_number` integer NOT NULL CHECK (> 0)
- `width_pt` double precision NULL
- `height_pt` double precision NULL
- `text_origin` text CHECK in (`text_layer`,`ocr`,`native`,`none`)
- UNIQUE `(processing_run_id, page_number)`

#### `document_blocks` (immutable evidence)
- `id` UUID PK
- `page_id` UUID FK → document_pages ON DELETE CASCADE
- `block_index` integer NOT NULL
- `kind` text CHECK in (`paragraph`,`heading`,`list_item`,`table_cell`,`line`,`unknown`)
- `text` text NOT NULL
- `confidence` double precision NULL CHECK (0..1)  // scope documented per block/pipeline
- `x0`, `y0`, `x1`, `y1` double precision NULL
- `char_start`, `char_end` integer NULL
- UNIQUE `(page_id, block_index)`
- No UPDATE path for evidence; deletion only via document purge/cascade.
- Note: blocks contain PII; encrypted storage/backups, strict access; never log text.

#### `profile_claims` (extraction/review ledger)
- `id` UUID PK
- `profile_id` UUID FK → candidate_profiles ON DELETE CASCADE
- `document_id` UUID NULL FK → documents ON DELETE CASCADE (claims derived from a document are purged with that document; accepted canonical profile rows persist with `source_claim_id = NULL`, preserving user-confirmed profile data while removing its document evidence link)
- `document_block_id` UUID NULL FK → document_blocks ON DELETE CASCADE
- `field_path` text NOT NULL (e.g. `experience.company`, `education.start`, `contact.email`)
- `raw_value` text NULL (verbatim source/OCR or manual input)
- `normalized_value` jsonb NULL
- `method` text NOT NULL (`section_parser`,`regex`,`llm`,`manual`, …)
- `extractor_version` text NOT NULL
- `confidence` double precision NULL
- `review_status` text NOT NULL default `pending` CHECK in (`pending`,`accepted`,`edited`,`rejected`)
- `reviewed_at` timestamptz NULL
- `supersedes_claim_id` UUID NULL FK → profile_claims
- `created_at`
- Constraint: `document_block_id IS NOT NULL OR method = 'manual'` (non-manual claims must have evidence).
- Indexes `(profile_id, review_status)`, `(document_id)`, `(document_block_id)`.

#### `experiences` (current reviewed profile)
- `id` UUID PK
- `profile_id` UUID FK → candidate_profiles ON DELETE CASCADE
- `source_claim_id` UUID NULL FK → profile_claims ON DELETE SET NULL
- `company`, `title`, `location`, `description` text NULL
- `start_raw`, `end_raw` text NULL (preserve exact CV text)
- `start_year`, `start_month` smallint NULL CHECK (month 1..12)
- `end_year`, `end_month` smallint NULL
- `is_current` bool NULL (tri-state knowledge: true/false/unknown)
- `date_precision` text NULL (`year`,`month`,`day`,`unknown`)
- `sort_order` integer NOT NULL default 0
- `review_status` text not null (`accepted` or user-edited; no pending rows in canonical table)
- `created_at`, `updated_at`
- Index `(profile_id, sort_order)`

This explicitly handles the real CV examples: `2025 - Dec 2026`, `2024 - 2025`, `2023 - Present`; never fabricate a day/month when not present.

#### `educations`
Same date fields as `experiences`, plus:
- `source_claim_id` UUID NULL FK
- `institution`, `degree`, `field_of_study`, `location`, `description`
- `start_raw`, `end_raw`, year/month fields, `is_current`, `date_precision`, `sort_order`, timestamps
- Index `(profile_id, sort_order)`

#### `skills`
- `id` UUID PK
- `profile_id` UUID FK → candidate_profiles ON DELETE CASCADE
- `name` text NOT NULL
- `normalized_name` text NOT NULL
- `category` text NULL
- `source_claim_id` UUID NULL FK → profile_claims
- `created_at`, `updated_at`
- UNIQUE `(profile_id, normalized_name)`

#### Optional profile sections (add only when in approved scope)
- `projects` (`name`, `description`, `url`, start/end raw/year/month, `source_claim_id`, sort order)
- `certifications` (`name`, `issuer`, `issued_raw`, `issued_year`, `issued_month`, `source_claim_id`)
- `publications` (`title`, `venue`, `year`, `url`, `source_claim_id`)
- `links` (`label`, `url`, `source_claim_id`) — storing CV links as URL text, not fetching them automatically.

All canonical section rows have a nullable `source_claim_id` so manual entries work; if both manual and document-backed values conflict, keep a new claim/revision rather than silently overwriting history.

#### `audit_events` (append-only)
- `id` UUID PK
- `user_id` UUID NULL FK → users
- `actor` text (`user`,`system`,`worker`)
- `entity_type`, `entity_id` text/UUID
- `action` text (`uploaded`,`processing_started`,`claim_accepted`,`claim_edited`,`document_deleted`, …)
- `before_state` jsonb NULL, `after_state` jsonb NULL (metadata/diffs; avoid duplicating full CV text)
- `created_at`
- Index `(user_id, created_at)`, `(entity_type, entity_id)`

#### `profile_revisions` (optional but recommended)
- `id`, `profile_id`, `version` integer, `snapshot` jsonb (reviewed profile only), `created_by`, `created_at`, UNIQUE `(profile_id, version)`
- Gives export/restore and an audit-friendly profile history without using it as the source of truth.

### 5.4 Key data rules

1. **Immutability of evidence:** `document_blocks` and original objects are immutable; reprocessing creates a new `processing_run` and new evidence rows; UI associates claims with the run used.
2. **Claim provenance constraint:** all automated claims require a `document_block_id`; manual claims use `method='manual'`.
3. **No automatic canonical writes:** only accepted/edited user decisions populate canonical `experiences`/`educations`/`skills` (or explicit import confirmation).
4. **Date fidelity:** preserve raw date text plus parsed precision; `is_current` nullable; do not infer day/month.
5. **Deletion:** user-initiated delete removes object storage file and document/evidence rows per policy; decide whether audit events retain non-content metadata (recommended) and ensure backups honour a documented retention window.
6. **Tenant isolation:** every query scoped by authenticated `user_id`/profile ownership; no IDOR by UUID guess.
7. **CSV is not the database:** Lumera's ten-column CSV is not imported as CareerPilot's schema; at most it can be an export format if later required.

## 6. Security, privacy, and operations

- **PII classification:** CVs contain identity/contact/employment data. Encrypt at rest (disk/Postgres/object store) and TLS in transit. Access only through authenticated, owner-scoped endpoints; no public file URLs.
- **Local OCR default:** OCR worker requires no outbound network. If an external LLM is later enabled, redact or send only necessary excerpts with explicit user consent/config.
- **Upload hardening:** allowlist MIME/extension, size limits, filename sanitisation, reject archives/encrypted PDFs unless explicitly supported, enforce page/image limits to bound CPU, run worker non-root with read-only root filesystem and resource limits; consider malware scanning before production.
- **Logging:** structured logs contain IDs, statuses, timings, error codes — never document text, emails, phone numbers, or claim values. Provider error messages may contain text; sanitise before logging.
- **Jobs:** queue payload only `document_id`; idempotent processing; bounded retries with backoff; job timeout kills runaway OCR; visible dead-letter/failed state.
- **Observability:** health/readiness endpoints; metrics for queue depth, processing duration, refusal rate, page/block counts, failure codes; alerting on worker backlog/failures.
- **Backups/restore:** encrypted DB and object backups; restore drill before production; deletion propagates to backups per stated retention policy.
- **Licensing:** confirm rights to vendor Lumera code and third-party library licences (notably PyMuPDF/AGPL or commercial terms; Tesseract/EasyOCR/OpenCV/scikit-image terms) with legal review before public/commercial deployment.

## 7. Testing and CI strategy

1. **Static checks:** formatter/linter/type checks for Python and TypeScript.
2. **Unit/contract tests:** adapter contract, deterministic CV extraction, date/number handling, review-state transitions; synthetic fixtures generated or tiny authored files; never commit the real CV/PII.
3. **Database tests:** migrations up/down on a disposable PostgreSQL; claim provenance constraints and deletion/cascade rules.
4. **API/UI tests:** upload limits, auth/ownership isolation, review accept/edit/reject flows, error states.
5. **OCR adapter tests:**
   - fake OCR engine for deterministic logic;
   - unchanged vendored Lumera tests (document expected skips of 2 `test_integration` tests when Lumera data is intentionally absent);
   - container smoke test with real Tesseract on generated text PDF/image/DOCX fixtures;
   - optional EasyOCR test only if optional dependency is included in image.
6. **Target-environment gate:** run in Docker on the pinned Python/Ubuntu/Tesseract combination; current measured host is Windows + Python 3.14.6 + EasyOCR only.
7. **Evaluation (not accuracy claim):** collect synthetic plus user-consented samples separately (not in repo); report per-field precision/recall and OCR error observations only when ground truth exists.
8. **Performance/resource tests:** large page count, high-resolution image, repeated/adaptive-OCR worst case; verify timeout/refusal rather than hung worker.

## 8. Key alternatives and recommendations

| Decision | Recommended | Alternative / trade-off |
|---|---|---|
| System shape | Modular monolith + worker | Microservices: unnecessary for current scale; more ops/failure points |
| Backend framework | FastAPI + TypeScript frontend | Django: faster built-in admin/auth if preferred; rest of design unchanged |
| Storage | Postgres + S3-compatible object store | Postgres blobs: simple but strains DB/backups; avoid for original files |
| OCR reuse | Vendor snapshot + adapter in worker | CLI subprocess: simpler isolation but loses structure/confidence; full fork/rewrite: more work/risk |
| Extraction | Deterministic parsers + human review first | LLM-first extraction: faster coding but hallucination/PII risk without evidence controls; defer |
| Data model | Relational entities + claim/evidence ledger | Document JSON only: fast initially but weak constraints/provenance/querying |

## 9. Decisions required before Phase 1

1. Approve this architecture direction and default stack (FastAPI/Next.js/Postgres/Redis/object storage) or specify alternatives (e.g. Django).
2. Confirm MVP document types and languages; confirm DOCX + PDF priority and whether Persian/Jalali is required.
3. Confirm whether LLM features are in scope; if yes, provider/local policy and PII handling.
4. Confirm deployment target (local Docker only vs hosted), auth method, and realistic retention/delete policy.
5. Resolve CV facts with the user (Section 6 of `repository-audit.md`) and confirm permission to use the local CV only as a private acceptance sample.
6. Confirm licence/redistribution rights for vendoring Lumera code and dependencies.
7. Provide GitHub repository/remote and authentication path for Phase commit/push.
