"""Privacy operations: user data export and account deletion."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .applications import application_detail, list_owned_applications
from .auth import add_audit_event
from .jobs import job_detail, list_owned_jobs
from .models import CandidateProfile, ProfileClaim, User
from .repository import document_summary, list_owned_documents
from .review import _claim_load_options, claim_dict, profile_dict


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def user_public(user: User) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "display_name": user.display_name,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def export_account_data(session: Session, *, user: User) -> dict:
    """Return a portable export of the authenticated user's owned data.

    Stored binary document files are deliberately not embedded; document
    metadata and reviewed profile/job/application data are included.
    """

    claims = list(
        session.scalars(
            select(ProfileClaim)
            .join(CandidateProfile, CandidateProfile.id == ProfileClaim.profile_id)
            .where(CandidateProfile.user_id == user.id)
            .options(*_claim_load_options())
            .order_by(ProfileClaim.created_at, ProfileClaim.id)
        ).all()
    )
    documents = list_owned_documents(session, user_id=user.id)
    jobs = list_owned_jobs(session, user_id=user.id)
    applications = list_owned_applications(session, user_id=user.id)
    return {
        "schema_version": "careerpilot-account-export-v1",
        "exported_at": utcnow().isoformat(),
        "user": user_public(user),
        "profile": profile_dict(session, user_id=user.id),
        "claims": [claim_dict(claim) for claim in claims],
        "documents": [document_summary(document) for document in documents],
        "jobs": [job_detail(job) for job in jobs],
        "applications": [application_detail(application) for application in applications],
    }


def account_storage_keys(session: Session, *, user_id: uuid.UUID) -> list[str]:
    return [document.storage_key for document in list_owned_documents(session, user_id=user_id)]


def delete_account(session: Session, *, user: User) -> list[str]:
    """Hard-delete the user and cascaded owned data; return storage keys to unlink."""

    storage_keys = account_storage_keys(session, user_id=user.id)
    user_id = user.id
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="user",
        entity_id=user_id,
        action="user.deleted",
        before_state={
            "user_id": str(user_id),
            "document_count": len(storage_keys),
        },
        after_state={"deleted": True, "hard_delete": True},
    )
    session.delete(user)
    session.flush()
    return storage_keys


__all__ = [
    "account_storage_keys",
    "delete_account",
    "export_account_data",
]
