# ADR-0005 — Phase 4 application tracker, deterministic cover letters, and JD file upload

- **Date:** 2026-12-25
- **Status:** Accepted for Phase 4 completion
- **Related:** `docs/adr/0004-phase-4-job-matching.md`, `docs/phase-4/scope.md`

## Context

The first Phase 4 slice added profile JSON export and pasted-text job matching.
The next Phase 4 step adds an application tracker, grounded cover-letter
drafting, and server-side job-description file upload (PDF/DOCX/TXT).

## Decisions

1. **Application tracker record per candidate profile.**
   `job_applications` stores optional linked `job_description_id` (SET NULL if
   the job is deleted), title/company snapshot, status
   (`saved`, `applied`, `interviewing`, `offer`, `rejected`, `withdrawn`),
   applied date, notes, and optional generated cover letter/evidence. All
   queries ownership-scope through `candidate_profiles.user_id`.

2. **Cover letter is deterministic and strictly grounded.**
   `packages/matching/cover_letter.py` builds text only from reviewed canonical
   profile fields/rows and matched terms already cited by the deterministic
   analysis. It never inserts gap terms (skills not evidenced in the reviewed
   profile) and never invents employers, dates, degrees, or contact details.
   Every fact used is listed in `cover_letter_evidence.citations` with
   `claim_id`, `field_path`, `section`, and snippet. Generation requires a linked
   job description (`409 JOB_REQUIRED` otherwise).

3. **Grounded cover letters are stored on the application.**
   Generating a letter refreshes the linked job analysis against the current
   profile, stores the letter plus evidence metadata, and records the audit
   event `application.cover_letter_generated` (counts/terms only, no letter
   text in audit state).

4. **Job description file upload is synchronous and bounded.**
   `POST /api/v1/jobs/upload` accepts PDF, DOCX, or TXT multipart files with the
   same metadata/content validation and size cap as document uploads, extracts
   text with the existing OCR adapter (`DocumentType.OTHER`), and saves it as a
   normal owned job description. Unsupported/empty/unreadable files fail with
   stable error codes; no job record is created on failure.

5. **UI extension.**
   The same minimal page provides JD file upload, application tracking with
   status updates, the linked job selector, and a grounded cover-letter view
   with citations.

## Consequences and limits

- Cover letters are structured templates filled only from reviewed data and
  matched job terms; they are not LLM-written prose. Style customization and
  LLM drafting remain Phase 6 or later.
- No application-specific notes are included in audit event payloads.
- Uploaded JD files are processed synchronously; scanned image-heavy PDFs can
  still be slower because OCR runs inside the request for this endpoint (bounded
  by existing adapter limits and upload size cap).
