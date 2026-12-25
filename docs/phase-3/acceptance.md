# Phase 3 Acceptance Evidence — CV Extraction and Human Review

- **Date:** 2026-12-25
- **Status:** Complete for Phase 3 scope — deterministic extraction, evidence-linked claims, review workflow, canonical reviewed profile, migrations, API + minimal UI, and synthetic/manual acceptance evidence.
- **Scope:** Phase 3 only: CV semantic extraction on top of persisted page/block evidence, claim review state machine, manual entries, canonical reviewed profile tables and provenance, review UI, and local CV manual acceptance. No job matching, cover letters, or LLM calls (Phases 4–6).

## Deliverables

- **Extraction package (`packages/extraction`):**
  - `dates.py` parses `YYYY`, `Mon YYYY`, `YYYY-MM`, `YYYY/MM`, `MM/YYYY`, ranges with `-`/`–`/`—`/`to`, and `Present`/`Current`/`Now`/`Ongoing`. No day field exists; inverted/ambiguous dates are preserved with warnings.
  - `schema.py` defines supported field paths (`contact.*`, `profile.*`, `<section>.entry`), cleaning, validation, and normalization for skills/emails/phones/URLs/dates.
  - `extractor.py` detects section headings (summary, experience/experiences, education, skills, projects, certifications, links), contact fields, header/headline, experience/education/project/certification entries, skills, and links; every proposal carries a `document_block_id`, raw text, normalized JSON, method `deterministic_rule`, and extractor version `careerpilot-cv-rules-v1`.
- **Migrations and models:** `migrations/versions/0002_phase3_review.py` and `packages/persistence/models.py` add `profile_field_claims`, `experiences`, `educations`, `projects`, `certifications`, `skills`, and `links`. Each canonical row has a unique `claim_id` FK (CASCADE) and `profile_id`; scalar fields are tied to the accepted claim via `profile_field_claims`. Migration `0003_claim_superseded` adds the `superseded` claim status used when a newer scalar claim replaces an earlier accepted/edited claim.
- **Review workflow:** `packages/persistence/review.py` implements proposal storage (`store_extracted_claims`), listing/filters/counts, `accept`/`edit`/`reject`/`reset` transitions, `add_manual_claim`, canonical projection/removal, and `remove_document_claims` so hard-deleting a document detaches its derived canonical values (manual entries survive).
- **Worker integration:** `packages/ingestion/jobs.py` runs extraction inside a savepoint at the end of `complete_run` for `cv` documents, replacing the previous pending proposals while retaining reviewed claims; extraction summary/warnings are stored in run metrics.
- **API:** `apps/api/main.py` adds:
  - `GET /api/v1/claims` (`status`, `section`, `document_id`, `limit`, `offset`; returns queue counts),
  - `GET /api/v1/claims/{id}` (with evidence page/block text),
  - `POST /api/v1/claims/{id}/{accept,edit,reject,reset}`,
  - `GET /api/v1/profile` (canonical reviewed profile only, with `field_sources` and `pending_claims`),
  - `POST /api/v1/profile/claims` (explicit manual entry, immediately canonical and marked manual).
- **UI:** `apps/api/index.html` provides the review queue with filters, side-by-side proposed value and source evidence, accept/edit-JSON/reject/reset actions, a manual-entry form, canonical reviewed profile view, document list, and upload flow.
- **Docs and CI:** `docs/adr/0003-phase-3-review-workflow.md`, updated `README.md`, and `.github/workflows/ci.yml` (Phase 3 unit + integration tests added to the integration job).

## Verified on host

Environment: Windows, Python 3.14.6, no PostgreSQL/Redis/FastAPI/SQLAlchemy installed on host.

```text
python -m compileall -q apps packages migrations tests   # exit 0
python -m pytest -q -p no:cacheprovider
36 passed, 3 skipped in 28.24s
```

- The 3 skips are the Phase 2 integration module, Phase 3 integration module, and real-Tesseract smoke (all require container/configured services).
- Phase 3 unit tests alone: `6 passed` — date parser/precision, claim validation, full-section extraction, inverted/missing dates, uppercase/plural headings, and safe no-text/malformed-input handling.

## Target container evidence

Image: `careerpilot-ai:phase3` (`c3e6cc1d22f9`), running the same Python 3.12.16 + Tesseract 5.3.0 + dependency set as `careerpilot-ai:phase2` with the Phase 3 source copied and installed (`pip install -e .`). Full test suite against disposable PostgreSQL 16 and Redis 7 with the real Tesseract smoke enabled:

```text
docker run --rm --network cp3net \
  -e CAREERPILOT_OCR_SMOKE=1 \
  -e CAREERPILOT_TEST_DATABASE_URL=postgresql+psycopg://careerpilot:careerpilot_dev_only@cp3-pg:5432/careerpilot_test \
  -e CAREERPILOT_TEST_REDIS_URL=redis://cp3-redis:6379/0 \
  careerpilot-ai:phase3 python -m pytest -q -p no:cacheprovider
45 passed, 1 warning in 123.50s
```

- The 1 warning is Starlette's upstream `TestClient` deprecation notice about `httpx`.
- The 45 passing tests include the Phase 1 adapter tests, real Tesseract smoke, 7 Phase 2 unit tests, 4 Phase 2 integration tests, 6 Phase 3 unit tests, and 4 Phase 3 integration tests.

Unchanged vendored Lumera tests:

```text
docker run --rm -w /app/vendor/lumera/shallows-ingest careerpilot-ai:phase3 python -m pytest -q -p no:cacheprovider
112 passed, 2 skipped in 17.46s
```

- The 2 skips remain the vendored integration tests whose Lumera `data/` is intentionally absent.

Alembic migration check against the disposable test database:

```text
alembic downgrade base && alembic upgrade head && alembic check
INFO  [alembic.runtime.migration] Running upgrade 0001_initial -> 0002_phase3_review, ...
No new upgrade operations detected.
alembic_exit=0
```

Compose validation and smoke:

```text
docker compose -f infra/docker-compose.yml config --quiet
compose_config_exit=0
```

Disposable Compose stack (`api` + `worker` + PostgreSQL + Redis, image `careerpilot-ai:phase3`), exercised through the real HTTP server:

```text
upload_status= uploaded final_status= processed run_status= succeeded claims_proposed= 7
pending_claims= 7 counts_pending= 7
profile_pending_claims= 6 has_full_name= False field_sources= 1
index_status= 200 index_has_review= True
delete_status= 200 after_delete_profile_full_name= None
```

- Confirms uvicorn serves the review UI, the worker extracts claims, accepting a claim projects it into `profile_field_sources`, the profile view excludes the remaining 6 pending claims, and document hard-delete removes the document-derived canonical value.

Fresh Dockerfile build: local attempts on this Windows host hit transient package-mirror download/hash errors, so the local `careerpilot-ai:phase3` image above was built by layering the updated source (including `pyproject.toml` with the new `extraction` package) onto the Phase 2 image and re-running the editable install. The GitHub Actions `CI` run for commit `1521f69` completed successfully (`run 51815750402`), including the `docker` job that performs a clean `docker build -f infra/Dockerfile` and the container test suite.

## Manual acceptance on the approved private CV (outside Git)

The canonical candidate CV at `careerpilot-ai-private/Masoud Shahrian_R.pdf` (outside the repository, never copied or committed) was processed locally with the OCR adapter and Phase 3 extractor. Only aggregate metrics were printed; no names, emails, phone numbers, employers, dates, or other CV text were written to Git or this document.

```text
pages= 3 blocks= 47 extractor= careerpilot-cv-rules-v1
sections_found= ['summary', 'skills', 'experience', 'projects', 'education', 'certifications']
total_claims= 66
by_field_path= {'certification.entry': 7, 'contact.email': 1, 'contact.full_name': 1,
                'contact.phone': 1, 'education.entry': 3, 'experience.entry': 6,
                'link.entry': 1, 'profile.summary': 1, 'project.entry': 5, 'skill.entry': 40}
warning_counts= {'missing_date': 8}
extraction_warnings= []
date_precision= {'unknown': 5, 'year': 9}
is_current_entries= 1
evidence_linked= 66 / 66
```

- The first inspection found the real CV uses uppercase/plural headings `EXPERIENCES` and `CERTIFICATION`; both aliases were added to the heading map and the CV was re-run with the results above.
- All 66 proposals have an evidence block link; no claims are auto-accepted. Items without parseable dates remain reviewable with `missing_date` warnings rather than fabricated dates.
- Known limitations from this check: `profile.headline` and `contact.location` were not proposed for this layout, and the rules remain English-centric heuristics. These are visible in the review queue (absent claims can be added manually) and are not hidden.

## Phase 3 exit criteria mapping

1. **Every canonical row traces to a reviewed claim and evidence block, or is marked manual.**
   - Canonical section rows store a non-null unique `claim_id`; scalar fields map through `profile_field_claims`. API responses include `claim_id`, `is_manual`, and `method`. Manual entries return `evidence: null` and `is_manual: true`.
2. **Pending/rejected claims never appear in canonical profile/API responses as confirmed facts.**
   - Integration test shows a fresh extracted queue has `pending_claims == len(claims)`, while `GET /api/v1/profile` returns no scalar/section values. Rejecting an accepted claim removes its projection; resetting to pending keeps it out. Accepting/editing creates the projection.
3. **Synthetic CV fixtures extract expected sections; low-confidence/unreadable inputs stay reviewable/refused.**
   - Unit test covers all sections from synthetic DOCX-like blocks, plus OCR single-block input, inverted dates, missing dates, and malformed structure. Integration test runs a synthetic DOCX through upload → worker → extraction → review API → canonical profile.
   - Phase 2 refusal paths remain intact; extraction is skipped for refused runs.
4. **Real CV manual acceptance notes recorded without committing PII.**
   - See the aggregate metrics above; no CV content or binary is in Git.
5. **CV discrepancies from Phase 0 are resolved in seeded/reviewed data, not silently guessed.**
   - Extraction only proposes `pending` claims; nothing is guessed or auto-confirmed. Date values keep raw strings/precision and flag ambiguity; conflicting/undated entries require human review or manual entry.

## Privacy and cleanup

- Automated tests use synthetic generated DOCX/PDF files and synthetic `example.test` emails; no real CV or Lumera data was uploaded to the test API/DB/storage.
- The private CV remains only at `careerpilot-ai-private/Masoud Shahrian_R.pdf`; no CV text/contact details/binary documents are tracked.
- Disposable Compose containers, volumes, and network, plus the standalone Phase 3 PostgreSQL/Redis test containers and network, were removed after verification.

## Known limits / open gates

- Extraction is deterministic heuristics only (no LLM); accuracy is not claimed. Complex layouts, non-English CVs, and headings outside the alias map may require manual entry or a later extractor version.
- One claim per section entry; the UI edits the entry as JSON. Split/merge of multi-role entries is deferred.
- `profile_field_claims` keeps one canonical scalar per field; accepting a newer claim replaces the previous link without deleting the earlier claim.
- `profile.headline`/`contact.location` and some non-standard section headings may be missed by the current rules.
- A clean local Dockerfile rebuild still depends on a stable package mirror; the GitHub Actions `docker` job provides the authoritative clean-build evidence.
- Public redistribution of the vendored Lumera snapshot remains gated on owner licence confirmation (ADR-0001), and Phase 2 temporary security defaults (ADR-0002) still apply.

## Post-review fixes (2026-12-25)

After an end-to-end project review, the following defects were fixed:

- **No silent truncation:** `packages/extraction/schema.py` validates raw text length before normalization and returns `422 INVALID_CLAIM_VALUE` for oversized scalar/entry values instead of truncating them.
- **Date invariants:** months require a matching year, `date_precision="month"` requires start year+month, and known dates may not use `unknown` precision; certification months require an issued year.
- **Scalar claim supersession:** accepting/editing/manual-adding a scalar claim marks other accepted/edited claims for the same field as `superseded` (audit `claim.superseded`, migration `0003_claim_superseded`), so exactly one canonical claim supplies a scalar field.
- **Read-only profile GET:** `GET /api/v1/profile` no longer creates a `candidate_profiles` row or commits; registration/manual entry remain the creation paths.
- **Delete ordering:** `DELETE /api/v1/documents/{id}` commits the database deletion first and then removes the stored object; storage cleanup failure is logged without leaving a dangling DB reference.
- **Extractor v2 robustness:** `packages/extraction/extractor.py` now matches uppercase, numbered, parenthesized, and Persian section headings; supports Persian months/digits and `YYYY.MM`/`MM.YYYY` dates; extracts labeled name/headline/location fields; and falls back to classifying date-anchored entries as experience/education when a CV has no recognizable section headings.
- **Plain text uploads:** `.txt` files (UTF-8/UTF-16/Windows-1256) are now accepted through upload validation and a new native text adapter (`packages/ocr_adapter/text.py`), with the UI/file input updated accordingly.
- **Documentation:** outdated Phase 1/Phase 2 remote and Phase 3-deferred statements were corrected.

Verification after these fixes:

```text
host:      38 passed, 3 skipped (integration/OCR smoke require container services)
container: 48 passed, 1 warning in 232.30s (careerpilot-ai:phase3-fix built on the Phase 2 runtime image)
alembic:   downgrade base -> upgrade head -> check: No new upgrade operations detected
```

The container suite includes the new `test_scalar_claim_supersede_semantics` integration test, expanded claim-validation unit assertions, and tests for heading variants, Persian dates/headings, unheaded CV fallback, and plain-text resume extraction.
