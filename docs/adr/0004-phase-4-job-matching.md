# ADR-0004 — Phase 4 deterministic job-description matching and reviewed profile export

- **Date:** 2026-12-25
- **Status:** Accepted for Phase 4 MVP
- **Related:** `docs/audit/phase-plan.md` (Phase 4), `docs/adr/0003-phase-3-review-workflow.md`

## Context

Phase 3 produces a canonical profile only from reviewed claims. Phase 4 needs a
product workflow that helps a candidate relate that reviewed profile to a job
description without inventing facts. The Phase 0 plan listed several candidate
workflows and required a scope gate before coding. This ADR records the chosen
MVP slice: **reviewed profile export + job-description matching**. Cover-letter
generation, application tracking, and LLM features remain out of scope for now.

## Decisions

1. **Deterministic matching only (no LLM).**
   `packages/matching` extracts skill terms from a job description using a
   curated multi-lingual (English/Persian) skill lexicon plus stopword-filtered
   requirement-section tokens. Matches are exact/alias checks against the
   canonical reviewed profile; no semantic inference is claimed.

2. **Grounding and citations.**
   The matcher indexes only the canonical profile served by
   `GET /api/v1/profile`: scalar fields with their `field_sources` claim, and
   section rows with their `claim_id`. Each matched term lists the profile
   entries that contain it (`field_path`, `section`, `claim_id`, `snippet`).
   Pending/rejected claims are never indexed. Unmatched terms are returned as
   gaps.

3. **Persist job descriptions with their analysis snapshot.**
   The `job_descriptions` table (migration `0004_phase4_jobs`) stores the
   owner's profile, optional title/company, raw job text, and the deterministic
   analysis JSON. A `POST /api/v1/jobs/{id}/analyze` action recomputes the
   analysis against the current reviewed profile; the profile row version and
   pending-claim count are recorded in the snapshot.

4. **Ownership isolation.**
   All job-description queries join through `candidate_profiles.user_id`; other
   users receive `404 JOB_NOT_FOUND` for read/analyze/delete. Audits record
   metadata and analysis counts, never job text.

5. **Reviewed JSON export.**
   `GET /api/v1/profile/export` returns the canonical profile with a
   `careerpilot-profile-v1` schema version and an attachment header for the
   minimal UI. It contains no pending/rejected claims.

6. **Minimal UI.**
   The existing vanilla HTML/JS review page gains a job-description form,
   saved-job list, matched-evidence/gap view, re-analyze/delete actions, and a
   reviewed-profile JSON download button.

## Consequences and limits

- Matching is term-level, not a quantified relevance score; coverage percent is
  simply matched terms divided by identified terms.
- The lexicon is intentionally finite and conservative; generic requirement
  tokens are also extracted, so unusual domain terms can appear as gaps or
  matches. Coverage must not be read as hiring probability or semantic fit.
- Job descriptions are currently pasted as text (no server-side JD file upload
  yet). Cover letters, application tracking, and LLM generation remain future
  phases (or Phase 6) and would require separate grounding/privacy gates.
