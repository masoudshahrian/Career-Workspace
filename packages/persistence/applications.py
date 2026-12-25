"""Ownership-scoped application tracker and grounded cover-letter persistence."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from matching import analyze_job_description, generate_cover_letter

from .auth import add_audit_event
from .jobs import get_owned_job
from .models import CandidateProfile, JobApplication, JobDescription
from .repository import get_or_create_profile
from .review import profile_dict

APPLICATION_STATUSES = ("saved", "applied", "interviewing", "offer", "rejected", "withdrawn")
_UNSET = object()


class ApplicationError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _date_iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _validate_status(status: str | None) -> str:
    normalized = (status or "saved").strip().lower()
    if normalized not in APPLICATION_STATUSES:
        raise ApplicationError(
            "INVALID_APPLICATION_STATUS",
            "status must be saved, applied, interviewing, offer, rejected, or withdrawn",
        )
    return normalized


def application_summary(app: JobApplication) -> dict:
    return {
        "id": str(app.id),
        "job_description_id": str(app.job_description_id) if app.job_description_id else None,
        "title": app.title,
        "company": app.company,
        "status": app.status,
        "applied_at": _date_iso(app.applied_at),
        "has_cover_letter": bool(app.cover_letter),
        "cover_letter_generated_at": _iso(app.cover_letter_generated_at),
        "created_at": _iso(app.created_at),
        "updated_at": _iso(app.updated_at),
    }


def application_detail(app: JobApplication) -> dict:
    data = application_summary(app)
    data["notes"] = app.notes
    data["cover_letter"] = app.cover_letter
    data["cover_letter_evidence"] = app.cover_letter_evidence or {}
    return data


def get_owned_application(
    session: Session,
    *,
    user_id: uuid.UUID,
    application_id: uuid.UUID,
    for_update: bool = False,
) -> JobApplication | None:
    statement = (
        select(JobApplication)
        .join(CandidateProfile, CandidateProfile.id == JobApplication.profile_id)
        .where(CandidateProfile.user_id == user_id, JobApplication.id == application_id)
    )
    if for_update:
        statement = statement.with_for_update()
    return session.scalar(statement)


def list_owned_applications(
    session: Session, *, user_id: uuid.UUID
) -> list[JobApplication]:
    return list(
        session.scalars(
            select(JobApplication)
            .join(CandidateProfile, CandidateProfile.id == JobApplication.profile_id)
            .where(CandidateProfile.user_id == user_id)
            .order_by(JobApplication.created_at.desc(), JobApplication.id.desc())
        ).all()
    )


def create_application(
    session: Session,
    *,
    user_id: uuid.UUID,
    job_description_id: uuid.UUID | None,
    title: str | None,
    company: str | None,
    status: str | None,
    applied_at: date | None,
    notes: str | None,
) -> JobApplication:
    profile = get_or_create_profile(session, user_id)
    job: JobDescription | None = None
    if job_description_id is not None:
        job = get_owned_job(session, user_id=user_id, job_id=job_description_id)
        if job is None:
            raise ApplicationError("JOB_NOT_FOUND", "Job description not found", 404)
    normalized_status = _validate_status(status)
    resolved_title = (title or (job.title if job else None) or "").strip()[:200] or None
    resolved_company = (company or (job.company if job else None) or "").strip()[:200] or None
    cleaned_notes = (notes or "").strip()[:5000] or None
    app = JobApplication(
        profile_id=profile.id,
        job_description_id=job.id if job else None,
        title=resolved_title,
        company=resolved_company,
        status=normalized_status,
        applied_at=applied_at,
        notes=cleaned_notes,
    )
    session.add(app)
    session.flush()
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="job_application",
        entity_id=app.id,
        action="application.created",
        after_state={
            "application_id": str(app.id),
            "job_description_id": str(app.job_description_id) if app.job_description_id else None,
            "status": app.status,
        },
    )
    return app


def update_application(
    session: Session,
    app: JobApplication,
    *,
    user_id: uuid.UUID,
    status: str | None | object = _UNSET,
    title: str | None | object = _UNSET,
    company: str | None | object = _UNSET,
    applied_at: date | None | object = _UNSET,
    notes: str | None | object = _UNSET,
) -> JobApplication:
    before = {
        "status": app.status,
        "title": app.title,
        "company": app.company,
        "applied_at": _date_iso(app.applied_at),
    }
    if status is not _UNSET:
        app.status = _validate_status(status if isinstance(status, str) else None)
    if title is not _UNSET:
        app.title = (str(title).strip()[:200] if title else None) or None
    if company is not _UNSET:
        app.company = (str(company).strip()[:200] if company else None) or None
    if applied_at is not _UNSET:
        if isinstance(applied_at, date):
            app.applied_at = applied_at
        else:
            app.applied_at = None
    if notes is not _UNSET:
        cleaned = (str(notes).strip()[:5000] if notes else None) or None
        app.notes = cleaned
    app.updated_at = utcnow()
    session.flush()
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="job_application",
        entity_id=app.id,
        action="application.updated",
        before_state=before,
        after_state={
            "status": app.status,
            "title": app.title,
            "company": app.company,
            "applied_at": _date_iso(app.applied_at),
        },
    )
    return app


def delete_application_record(
    session: Session, app: JobApplication, *, user_id: uuid.UUID
) -> None:
    app_id = app.id
    before = {
        "application_id": str(app_id),
        "job_description_id": str(app.job_description_id) if app.job_description_id else None,
        "status": app.status,
    }
    session.delete(app)
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="job_application",
        entity_id=app_id,
        action="application.deleted",
        before_state=before,
        after_state={"deleted": True, "hard_delete": True},
    )
    session.flush()


def generate_application_cover_letter(
    session: Session,
    app: JobApplication,
    *,
    user_id: uuid.UUID,
) -> JobApplication:
    if app.job_description_id is None:
        raise ApplicationError(
            "JOB_REQUIRED",
            "Link a job description before generating a grounded cover letter",
            409,
        )
    job = session.get(JobDescription, app.job_description_id)
    if job is None:
        raise ApplicationError("JOB_NOT_FOUND", "Linked job description not found", 404)
    profile_data = profile_dict(session, user_id=user_id)
    analysis = analyze_job_description(job.raw_text, profile_data)
    job.analysis = analysis
    job.updated_at = utcnow()
    letter = generate_cover_letter(
        profile_data,
        job_title=job.title or app.title,
        company=job.company or app.company,
        analysis=analysis,
    )
    app.cover_letter = letter["content"]
    app.cover_letter_evidence = {
        "citations": letter["citations"],
        "used_terms": letter["used_terms"],
        "gap_terms": letter["gap_terms"],
        "profile_row_version": (profile_data.get("profile") or {}).get("row_version"),
        "pending_claims": profile_data.get("pending_claims", 0),
    }
    app.cover_letter_generated_at = utcnow()
    app.updated_at = utcnow()
    session.flush()
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="job_application",
        entity_id=app.id,
        action="application.cover_letter_generated",
        after_state={
            "application_id": str(app.id),
            "job_description_id": str(job.id),
            "used_terms": letter["used_terms"],
            "citation_count": len(letter["citations"]),
            "gap_terms": letter["gap_terms"],
        },
    )
    return app


__all__ = [
    "APPLICATION_STATUSES",
    "ApplicationError",
    "application_detail",
    "application_summary",
    "create_application",
    "delete_application_record",
    "generate_application_cover_letter",
    "get_owned_application",
    "list_owned_applications",
    "update_application",
]
