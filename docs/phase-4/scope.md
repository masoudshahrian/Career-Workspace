# Phase 4 MVP Scope — Reviewed Profile Export and Job-Description Matching

- **Date:** 2026-12-25
- **Status:** Completed Phase 4 scope: reviewed profile JSON export + deterministic job-description matching + application tracker + grounded cover letters + JD file upload.
- **Non-goals for this slice:** LLM extraction/generation, job-board integrations, user-editable letter templates, analytics dashboards.

## 1. User flows

1. A signed-in user reviews/accepted claims (Phase 3) and can download the
   canonical reviewed profile as JSON (`GET /api/v1/profile/export`).
2. The user pastes a job description (with optional title/company) into the
   review UI or `POST /api/v1/jobs`.
3. The backend extracts requirement terms and matches them against **only**
   canonical reviewed profile data, returning:
   - matched terms with cited `claim_id`, `field_path`, `section`, `snippet`;
   - gaps (terms with no reviewed profile evidence);
   - counts, coverage percentage, profile row version, and pending-claim count.
4. The user can list/view saved job descriptions, recompute the analysis after
   changing reviewed profile data (`POST /api/v1/jobs/{id}/analyze`), and delete
   a job description.
5. The user can upload a job-description file (PDF/DOCX/TXT) instead of pasting
   text (`POST /api/v1/jobs/upload`).
6. The user can create tracked applications (optionally linked to a job
   description), update status/applied date/notes, and delete applications.
7. For an application linked to a job description, the user can generate a
   deterministic cover letter grounded in reviewed profile claims and cited
   matched terms; gap terms are never claimed in the letter.
8. From the reviewed profile and a job title (+ optional location), the user can
   search public job APIs online (`POST /api/v1/jobs/search`); results are
   ranked deterministically against the reviewed profile and link to original
   listings. Optional Adzuna config extends search beyond remote job boards.

## 2. Grounding rules

- No pending or rejected claim appears in matched evidence.
- No matched term can exist without a reviewed profile source.
- No invented employers, dates, degrees, or skills are generated.
- The job text is stored per owner and never mixed across users.

## 3. API surface

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/profile/export` | Download canonical reviewed profile JSON (`careerpilot-profile-v1`) |
| `POST` | `/api/v1/jobs` | Save a pasted job description and compute analysis |
| `GET` | `/api/v1/jobs` | List owned job descriptions with match summaries |
| `GET` | `/api/v1/jobs/{id}` | Full job text + analysis with citations |
| `POST` | `/api/v1/jobs/{id}/analyze` | Recompute against the current reviewed profile |
| `DELETE` | `/api/v1/jobs/{id}` | Delete owned job description |
| `POST` | `/api/v1/jobs/upload` | Upload PDF/DOCX/TXT job description and analyze it |
| `POST` | `/api/v1/jobs/search` | Search public job APIs by title and rank against reviewed profile |
| `POST` | `/api/v1/applications` | Create a tracked application (optional job link) |
| `GET` | `/api/v1/applications` | List owned applications |
| `GET` | `/api/v1/applications/{id}` | Application detail incl. cover letter and citations |
| `PATCH` | `/api/v1/applications/{id}` | Update status/title/company/applied date/notes |
| `POST` | `/api/v1/applications/{id}/cover-letter` | Generate/refresh a grounded cover letter |
| `DELETE` | `/api/v1/applications/{id}` | Delete owned application |

## 4. Acceptance checks

- Synthetic integration test creates a reviewed profile, saves a JD, and gets
  matched terms with claim citations plus gaps.
- Cross-user tests prove another user cannot read/re-analyze/delete the job.
- Re-analysis after adding a missing reviewed skill closes that gap.
- Profile export excludes pending/rejected claims and includes schema metadata.
- JD file upload accepts TXT and DOCX (and rejects unsupported/empty files).
- Application tracker enforces ownership, validates statuses, and persists linked jobs.
- Grounded cover letter includes matched profile facts with claim citations and never includes gap terms.
- Online job search queries public providers, handles provider failures with warnings, dedupes listings, and ranks them by matched reviewed terms.
- All tests remain synthetic; no real CV/JD PII is committed.
