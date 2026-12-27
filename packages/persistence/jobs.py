"""Ownership-scoped job description persistence and analysis refreshes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from matching import analyze_job_description

from .auth import add_audit_event
from .models import CandidateProfile, JobDescription
from .repository import get_or_create_profile
from .review import profile_dict


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _analysis_summary(analysis: dict | None) -> dict:
    data = analysis or {}
    return {
        "matched_count": int(data.get("matched_count", 0) or 0),
        "gap_count": int(data.get("gap_count", 0) or 0),
        "term_count": int(data.get("term_count", 0) or 0),
        "coverage_percent": float(data.get("coverage_percent", 0.0) or 0.0),
        "summary": data.get("summary", ""),
    }


def job_summary(job: JobDescription) -> dict:
    return {
        "id": str(job.id),
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "source": job.source,
        "source_url": job.source_url,
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
        **_analysis_summary(job.analysis),
    }


def job_detail(job: JobDescription) -> dict:
    data = job_summary(job)
    data["raw_text"] = job.raw_text
    data["analysis"] = job.analysis or {}
    return data


def get_owned_job(
    session: Session,
    *,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    for_update: bool = False,
) -> JobDescription | None:
    statement = (
        select(JobDescription)
        .join(CandidateProfile, CandidateProfile.id == JobDescription.profile_id)
        .where(CandidateProfile.user_id == user_id, JobDescription.id == job_id)
    )
    if for_update:
        statement = statement.with_for_update()
    return session.scalar(statement)


def list_owned_jobs(session: Session, *, user_id: uuid.UUID) -> list[JobDescription]:
    return list(
        session.scalars(
            select(JobDescription)
            .join(CandidateProfile, CandidateProfile.id == JobDescription.profile_id)
            .where(CandidateProfile.user_id == user_id)
            .order_by(JobDescription.created_at.desc(), JobDescription.id.desc())
        ).all()
    )


def _analyze_for_user(session: Session, *, user_id: uuid.UUID, raw_text: str) -> dict:
    profile_data = profile_dict(session, user_id=user_id)
    return analyze_job_description(raw_text, profile_data)


def _clean_optional(value: str | None, max_length: int) -> str | None:
    cleaned = (value or "").strip()
    return cleaned[:max_length] or None


def create_job(
    session: Session,
    *,
    user_id: uuid.UUID,
    title: str | None,
    company: str | None,
    raw_text: str,
    location: str | None = None,
    source: str | None = None,
    source_url: str | None = None,
) -> JobDescription:
    text = raw_text.strip()
    if not text:
        raise ValueError("Job description text must not be empty")
    location_value = _clean_optional(location, 200)
    source_value = _clean_optional(source, 64)
    url_value = _clean_optional(source_url, 2048)
    if url_value and not url_value.lower().startswith(("http://", "https://")):
        raise ValueError("source_url must be an http(s) URL")
    profile = get_or_create_profile(session, user_id)
    analysis = _analyze_for_user(session, user_id=user_id, raw_text=text)
    job = JobDescription(
        profile_id=profile.id,
        title=(title or "").strip()[:200] or None,
        company=(company or "").strip()[:200] or None,
        location=location_value,
        source=source_value,
        source_url=url_value,
        raw_text=text,
        analysis=analysis,
    )
    session.add(job)
    session.flush()
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="job_description",
        entity_id=job.id,
        action="job.created",
        after_state={
            "job_id": str(job.id),
            "profile_id": str(profile.id),
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "source": job.source,
            "source_url": job.source_url,
            **_analysis_summary(analysis),
        },
    )
    return job


def refresh_job(session: Session, job: JobDescription, *, user_id: uuid.UUID) -> JobDescription:
    analysis = _analyze_for_user(session, user_id=user_id, raw_text=job.raw_text)
    job.analysis = analysis
    job.updated_at = utcnow()
    session.flush()
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="job_description",
        entity_id=job.id,
        action="job.reanalyzed",
        after_state={
            "job_id": str(job.id),
            "profile_id": str(job.profile_id),
            **_analysis_summary(analysis),
        },
    )
    return job


def delete_job_record(session: Session, job: JobDescription, *, user_id: uuid.UUID) -> None:
    job_id = job.id
    before = {
        "job_id": str(job_id),
        "title": job.title,
        "company": job.company,
    }
    session.delete(job)
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="job_description",
        entity_id=job_id,
        action="job.deleted",
        before_state=before,
        after_state={"deleted": True, "hard_delete": True},
    )
    session.flush()


__all__ = [
    "create_job",
    "delete_job_record",
    "get_owned_job",
    "job_detail",
    "job_summary",
    "list_owned_jobs",
    "refresh_job",
]
