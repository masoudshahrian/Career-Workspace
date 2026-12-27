# ADR-0003 — Phase 3 deterministic CV extraction and human review workflow

- **Date:** 2026-12-25
- **Status:** Accepted for Phase 3 implementation
- **Related:** `docs/audit/phase-plan.md` (Phase 3), `docs/adr/0002-phase-2-ingestion-defaults.md`

## Context

Phase 2 persists immutable page/block evidence and a `profile_claims` table with a
`pending` default. Phase 3 must turn those blocks into reviewable claims and only
promote reviewed claims into a canonical candidate profile. The product rule is
explicit: no guessed facts, no fabricated dates, and pending/rejected claims must
never be served as confirmed profile data.

## Decisions

1. **Deterministic rules extraction only (no LLM in Phase 3).**
   `packages/extraction` parses section headings (summary, experience, education,
   skills, projects, certifications, links), header contact fields, and date
   ranges with regex rules, including tolerant heading matching and Persian
   headings/months/digits plus an unheaded fallback. Extractor version is
   recorded on every claim (`careerpilot-cv-rules-v2`). The optional LLM layer
   remains Phase 6.

2. **Evidence link and raw/normalized values are mandatory.**
   Every extracted claim stores `field_path`, `raw_value` (verbatim source text),
   `normalized_value` (validated JSON), `method`, `extractor_version`,
   `confidence` where meaningful, and `document_block_id`. Manual claims use
   `method="manual"` and `document_block_id=NULL` (allowed by the existing check
   constraint), and are marked `is_manual` in canonical responses.

3. **Section entries are one claim each (`<section>.entry`).**
   Experience, education, project, certification, skill, and link entries are
   stored as JSON objects on the section path rather than one claim per subfield.
   This keeps review atomic (accept/edit/reject one entry), supports the
   `profile_claims.normalized_value` JSONB column, and avoids split/merge in the
   first iteration.

4. **Date semantics preserve raw strings and precision.**
   Supported forms: `YYYY`, `Mon YYYY`, `YYYY-MM`, `YYYY/MM`, `MM/YYYY`, range
   separators `-`, `–`, `—`, `to`, and `Present`/`Current`/`Now`/`Ongoing`.
   No day field exists. Missing/inverted dates are never corrected: the verbatim
   value is kept with `date_precision`, nullable date parts, and warnings
   (`missing_date`, `ambiguous_date`, `end_before_start`, `year_out_of_range`).

5. **Canonical tables are projections of reviewed claims.**
   New tables `experiences`, `educations`, `projects`, `certifications`,
   `skills`, `links` (migration `0002_phase3_review`) each carry a unique
   `claim_id` FK and `profile_id`. Scalar profile fields are linked to the claim
   that supplied them through `profile_field_claims` (one accepted claim per
   field). Pending or rejected claims are never projected.

6. **State transitions.**
   `pending -> accepted | edited | rejected`; `rejected -> pending` (reset);
   `accepted | edited -> rejected | pending`; an edited claim keeps status
   `edited`. Rejecting or resetting removes the canonical row (or recomputes the
   scalar to the newest remaining accepted claim/clear). Accept/edit on a
   rejected claim is refused with `409 CLAIM_REJECTED`. Unsupported field paths
   or invalid values return `422 INVALID_CLAIM_VALUE`.
   For scalar fields, accepting, editing, or manually adding a claim marks any
   other accepted/edited claim for the same field as `superseded` (audit action
   `claim.superseded`), so exactly one canonical claim supplies each scalar.
   `POST /api/v1/claims/accept-all` is a single final-approval action: it
   accepts every currently `pending` claim for the user (optionally scoped by
   `document_id`/`section`) through the same `accept_claim` transition, so
   each claim is audited and scalar supersede semantics still apply. Rejected
   claims are not touched and stay rejected.

7. **Extraction runs at the end of worker completion.**
   `complete_run` persists blocks and calls `store_extracted_claims` inside a
   savepoint for `cv` documents. A previous extraction's `pending` claims for
   the same document are replaced; reviewed claims are kept. Extraction failure
   is recorded as an extraction warning without discarding the persisted
   evidence.

8. **Document deletion detaches derived canonical data.**
   Hard delete continues from Phase 2; before deleting a document, claims
   sourced from it are detached from the canonical profile (scalar fields are
   recomputed or cleared, section rows removed) so deleted evidence cannot
   remain as confirmed facts. Manual entries survive.

## Consequences and limits

- Heuristics are English-centric and tuned to common CV layouts; accuracy is
  not claimed. Low-confidence/undated entries remain reviewable with warnings
  or are skipped when no header field can be identified.
- One claim per entry means partial editing happens by editing the JSON object
  in the minimal UI; merge/split of entries is deferred.
- No day-level dates are represented anywhere, matching the "no fabricated
  precision" rule.
- `profile_field_claims` enforces one accepted scalar per field; accepting a
  newer claim replaces the previous link without deleting the earlier claim.
- The minimal UI is deliberately simple (vanilla HTML/JS served by the API),
  with the API as the contract of record.
