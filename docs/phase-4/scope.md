# Phase 4 MVP Scope — Reviewed Profile Export and Job-Description Matching

- **Date:** 2026-12-25
- **Status:** Approved scope for Phase 4 implementation (user instruction: "فاز 4 رو شروع کن")
- **Workflows selected:** reviewed profile JSON export + deterministic job-description matching.
- **Non-goals for this slice:** cover-letter generation, application tracker, LLM extraction/generation, job-board integrations.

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

## 4. Acceptance checks

- Synthetic integration test creates a reviewed profile, saves a JD, and gets
  matched terms with claim citations plus gaps.
- Cross-user tests prove another user cannot read/re-analyze/delete the job.
- Re-analysis after adding a missing reviewed skill closes that gap.
- Profile export excludes pending/rejected claims and includes schema metadata.
- All tests remain synthetic; no real CV/JD PII is committed.
