"""Claim review workflow and reviewed-profile canonical projection (Phase 3).

Canonical profile rows are created only from accepted/edited claims or from
explicit manual claims. Pending and rejected claims never appear in the
canonical profile response.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from extraction import (
    EXTRACTOR_METHOD,
    EXTRACTOR_VERSION,
    EvidenceBlock,
    ClaimValidationError,
    clean_text,
    extract_cv_claims,
    validate_claim_value,
)

from .auth import add_audit_event
from .models import (
    CandidateProfile,
    Certification,
    Document,
    DocumentBlock,
    Education,
    Experience,
    Link,
    ProfileClaim,
    ProfileFieldClaim,
    Project,
    Skill,
)

REVIEW_STATUSES = ("pending", "accepted", "edited", "rejected", "superseded")
CANONICAL_STATUSES = frozenset({"accepted", "edited"})
CLAIM_SECTIONS = (
    "contact",
    "profile",
    "experience",
    "education",
    "project",
    "certification",
    "skill",
    "link",
)

SCALAR_COLUMNS: dict[str, str] = {
    "contact.full_name": "full_name",
    "contact.email": "email",
    "contact.phone": "phone",
    "contact.location": "location",
    "profile.headline": "headline",
    "profile.summary": "summary",
}

ENTRY_MODELS: dict[str, type] = {
    "experience.entry": Experience,
    "education.entry": Education,
    "project.entry": Project,
    "certification.entry": Certification,
    "skill.entry": Skill,
    "link.entry": Link,
}

ENTRY_FIELDS: dict[str, tuple[str, ...]] = {
    "experience.entry": (
        "company",
        "title",
        "location",
        "description",
        "start_raw",
        "end_raw",
        "start_year",
        "start_month",
        "end_year",
        "end_month",
        "is_current",
        "date_precision",
    ),
    "education.entry": (
        "institution",
        "degree",
        "field_of_study",
        "location",
        "description",
        "start_raw",
        "end_raw",
        "start_year",
        "start_month",
        "end_year",
        "end_month",
        "is_current",
        "date_precision",
    ),
    "project.entry": (
        "name",
        "description",
        "url",
        "start_raw",
        "end_raw",
        "start_year",
        "start_month",
        "end_year",
        "end_month",
        "is_current",
        "date_precision",
    ),
    "certification.entry": (
        "name",
        "issuer",
        "issued_raw",
        "issued_year",
        "issued_month",
    ),
    "skill.entry": ("name", "normalized_name", "category"),
    "link.entry": ("label", "url"),
}


class ClaimReviewError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _block_dict(block: DocumentBlock | None) -> dict | None:
    if block is None:
        return None
    bbox = None
    if None not in (block.x0, block.y0, block.x1, block.y1):
        bbox = [block.x0, block.y0, block.x1, block.y1]
    page = block.page
    return {
        "id": str(block.id),
        "page_number": page.page_number if page is not None else None,
        "block_index": block.block_index,
        "kind": block.kind,
        "source": block.source,
        "text": block.text,
        "confidence": block.confidence,
        "bbox": bbox,
    }


def claim_dict(claim: ProfileClaim) -> dict:
    normalized = dict(claim.normalized_value or {})
    warnings = normalized.get("warnings", [])
    if not isinstance(warnings, list):
        warnings = []
    document = claim.document
    return {
        "id": str(claim.id),
        "profile_id": str(claim.profile_id),
        "document_id": str(claim.document_id) if claim.document_id else None,
        "document_filename": document.original_filename if document is not None else None,
        "field_path": claim.field_path,
        "section": claim.field_path.split(".", 1)[0],
        "raw_value": claim.raw_value,
        "normalized_value": normalized,
        "method": claim.method,
        "extractor_version": claim.extractor_version,
        "confidence": claim.confidence,
        "review_status": claim.review_status,
        "reviewed_at": _iso(claim.reviewed_at),
        "created_at": _iso(claim.created_at),
        "warnings": warnings,
        "evidence": _block_dict(claim.document_block),
    }


def _claim_load_options():
    return (
        selectinload(ProfileClaim.document_block).selectinload(DocumentBlock.page),
        selectinload(ProfileClaim.document),
    )


def get_owned_claim(
    session: Session,
    *,
    user_id: uuid.UUID,
    claim_id: uuid.UUID,
    for_update: bool = False,
) -> ProfileClaim | None:
    statement = (
        select(ProfileClaim)
        .join(CandidateProfile, CandidateProfile.id == ProfileClaim.profile_id)
        .where(CandidateProfile.user_id == user_id, ProfileClaim.id == claim_id)
        .options(*_claim_load_options())
    )
    if for_update:
        statement = statement.with_for_update()
    return session.scalar(statement)


def _claim_filters(
    *,
    user_id: uuid.UUID,
    status: str | None,
    document_id: uuid.UUID | None,
    section: str | None,
) -> list[Any]:
    filters: list[Any] = [CandidateProfile.user_id == user_id]
    if status and status != "all":
        if status not in REVIEW_STATUSES:
            raise ClaimReviewError(
                "INVALID_REVIEW_STATUS",
                "status must be pending, accepted, edited, rejected, or all",
                422,
            )
        filters.append(ProfileClaim.review_status == status)
    if document_id is not None:
        filters.append(ProfileClaim.document_id == document_id)
    if section:
        if section not in CLAIM_SECTIONS:
            raise ClaimReviewError("INVALID_SECTION", "Unknown claim section", 422)
        filters.append(ProfileClaim.field_path.like(f"{section}.%"))
    return filters


def list_owned_claims(
    session: Session,
    *,
    user_id: uuid.UUID,
    status: str | None = "pending",
    document_id: uuid.UUID | None = None,
    section: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[ProfileClaim]:
    filters = _claim_filters(
        user_id=user_id,
        status=status,
        document_id=document_id,
        section=section,
    )
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    return list(
        session.scalars(
            select(ProfileClaim)
            .join(CandidateProfile, CandidateProfile.id == ProfileClaim.profile_id)
            .where(*filters)
            .options(*_claim_load_options())
            .order_by(ProfileClaim.created_at, ProfileClaim.id)
            .limit(limit)
            .offset(offset)
        ).all()
    )


def claim_queue_counts(session: Session, *, user_id: uuid.UUID) -> dict[str, int]:
    rows = session.execute(
        select(ProfileClaim.review_status, func.count())
        .join(CandidateProfile, CandidateProfile.id == ProfileClaim.profile_id)
        .where(CandidateProfile.user_id == user_id)
        .group_by(ProfileClaim.review_status)
    ).all()
    counts = {status: 0 for status in REVIEW_STATUSES}
    for status, count in rows:
        if status in counts:
            counts[status] = int(count)
    counts["all"] = sum(counts.values())
    return counts


def _claim_audit_state(claim: ProfileClaim) -> dict:
    return {
        "claim_id": str(claim.id),
        "profile_id": str(claim.profile_id),
        "document_id": str(claim.document_id) if claim.document_id else None,
        "field_path": claim.field_path,
        "review_status": claim.review_status,
    }


def _canonical_row(model: type, claim: ProfileClaim) -> Any:
    if model is Experience:
        return Experience(
            profile_id=claim.profile_id,
            claim_id=claim.id,
            company=None,
        )
    if model is Education:
        return Education(profile_id=claim.profile_id, claim_id=claim.id)
    if model is Project:
        return Project(profile_id=claim.profile_id, claim_id=claim.id, name="")
    if model is Certification:
        return Certification(profile_id=claim.profile_id, claim_id=claim.id, name="")
    if model is Skill:
        return Skill(profile_id=claim.profile_id, claim_id=claim.id, name="", normalized_name="")
    return Link(profile_id=claim.profile_id, claim_id=claim.id, label="", url="")


def _remove_entry_for_claim(session: Session, claim: ProfileClaim) -> None:
    model = ENTRY_MODELS.get(claim.field_path)
    if model is None:
        return
    session.execute(delete(model).where(model.claim_id == claim.id))


def _apply_scalar(session: Session, claim: ProfileClaim) -> None:
    column = SCALAR_COLUMNS.get(claim.field_path)
    if column is None:
        return
    profile = session.get(CandidateProfile, claim.profile_id)
    if profile is None:
        return
    value = (claim.normalized_value or {}).get("value")
    link = session.scalar(
        select(ProfileFieldClaim).where(
            ProfileFieldClaim.profile_id == claim.profile_id,
            ProfileFieldClaim.field_path == claim.field_path,
        )
    )
    if link is None:
        previous_claim_id = None
        link = ProfileFieldClaim(
            profile_id=claim.profile_id,
            field_path=claim.field_path,
            claim_id=claim.id,
        )
        session.add(link)
    else:
        previous_claim_id = link.claim_id
        link.claim_id = claim.id
    old_value = getattr(profile, column)
    if old_value != value or previous_claim_id != claim.id:
        setattr(profile, column, value)
        profile.row_version = int(profile.row_version or 0) + 1
        profile.updated_at = utcnow()
    session.flush()


def _supersede_scalar_claims(
    session: Session,
    claim: ProfileClaim,
    *,
    user_id: uuid.UUID,
) -> list[ProfileClaim]:
    """Keep exactly one canonical claim for a scalar profile field."""

    if claim.field_path not in SCALAR_COLUMNS:
        return []
    others = list(
        session.scalars(
            select(ProfileClaim).where(
                ProfileClaim.profile_id == claim.profile_id,
                ProfileClaim.field_path == claim.field_path,
                ProfileClaim.review_status.in_(CANONICAL_STATUSES),
                ProfileClaim.id != claim.id,
            )
        ).all()
    )
    now = utcnow()
    for other in others:
        before = other.review_status
        other.review_status = "superseded"
        other.reviewed_at = now
        add_audit_event(
            session,
            user_id=user_id,
            actor="user",
            entity_type="profile_claim",
            entity_id=other.id,
            action="claim.superseded",
            before_state={"review_status": before, "field_path": other.field_path},
            after_state=_claim_audit_state(other),
        )
    session.flush()
    return others


def _recompute_scalar(
    session: Session,
    profile_id: uuid.UUID,
    field_path: str,
    *,
    exclude_claim_ids: frozenset[uuid.UUID] = frozenset(),
) -> None:
    column = SCALAR_COLUMNS.get(field_path)
    if column is None:
        return
    profile = session.get(CandidateProfile, profile_id)
    if profile is None:
        return
    link = session.scalar(
        select(ProfileFieldClaim).where(
            ProfileFieldClaim.profile_id == profile_id,
            ProfileFieldClaim.field_path == field_path,
        )
    )
    if link is None:
        return
    query = select(ProfileClaim).where(
        ProfileClaim.profile_id == profile_id,
        ProfileClaim.field_path == field_path,
        ProfileClaim.review_status.in_(CANONICAL_STATUSES),
    )
    if exclude_claim_ids:
        query = query.where(ProfileClaim.id.notin_(exclude_claim_ids))
    replacement = session.scalar(
        query.order_by(
            func.coalesce(ProfileClaim.reviewed_at, ProfileClaim.created_at).desc(),
            ProfileClaim.created_at.desc(),
        ).limit(1)
    )
    old_value = getattr(profile, column)
    if replacement is not None:
        new_value = (replacement.normalized_value or {}).get("value")
        link.claim_id = replacement.id
        setattr(profile, column, new_value)
    else:
        session.delete(link)
        new_value = None
        setattr(profile, column, None)
    if old_value != new_value:
        profile.row_version = int(profile.row_version or 0) + 1
        profile.updated_at = utcnow()
    session.flush()


def _apply_entry(session: Session, claim: ProfileClaim) -> None:
    model = ENTRY_MODELS.get(claim.field_path)
    if model is None:
        return
    normalized = claim.normalized_value or {}
    fields = ENTRY_FIELDS[claim.field_path]
    row = session.scalar(select(model).where(model.claim_id == claim.id))
    if row is None:
        row = _canonical_row(model, claim)
        session.add(row)
    for field in fields:
        setattr(row, field, normalized.get(field))
    if model in (Experience, Education, Project):
        row.date_precision = normalized.get("date_precision") or "unknown"
    row.updated_at = utcnow()
    session.flush()


def apply_claim(session: Session, claim: ProfileClaim) -> None:
    """Project an accepted/edited claim into canonical profile tables."""

    if claim.review_status not in CANONICAL_STATUSES:
        remove_claim(session, claim)
        return
    if not claim.field_path or claim.normalized_value is None:
        raise ClaimValidationError("claim has no reviewable value")
    if claim.field_path in SCALAR_COLUMNS:
        _remove_entry_for_claim(session, claim)
        _apply_scalar(session, claim)
    elif claim.field_path in ENTRY_MODELS:
        _apply_entry(session, claim)
    else:
        raise ClaimValidationError("unsupported field_path")


def remove_claim(
    session: Session,
    claim: ProfileClaim,
    *,
    exclude_claim_ids: frozenset[uuid.UUID] = frozenset(),
) -> None:
    """Remove any canonical projection currently traced to this claim."""

    if claim.field_path in SCALAR_COLUMNS:
        link = session.scalar(
            select(ProfileFieldClaim).where(
                ProfileFieldClaim.claim_id == claim.id,
            )
        )
        if link is not None:
            _recompute_scalar(
                session,
                claim.profile_id,
                claim.field_path,
                exclude_claim_ids=exclude_claim_ids,
            )
    else:
        _remove_entry_for_claim(session, claim)
    session.flush()


def accept_claim(
    session: Session,
    claim: ProfileClaim,
    *,
    user_id: uuid.UUID,
    normalized_value: Any | None = None,
) -> ProfileClaim:
    if claim.review_status == "rejected":
        raise ClaimReviewError(
            "CLAIM_REJECTED",
            "Rejected claim must be reset before it can be accepted",
        )
    before = claim.review_status
    if normalized_value is not None:
        validated = validate_claim_value(claim.field_path, normalized_value)
        changed = validated != dict(claim.normalized_value or {})
        claim.normalized_value = validated
        claim.review_status = "edited" if changed else "accepted"
    else:
        claim.review_status = "accepted"
    claim.reviewed_at = utcnow()
    apply_claim(session, claim)
    _supersede_scalar_claims(session, claim, user_id=user_id)
    action = "claim.edited" if claim.review_status == "edited" else "claim.accepted"
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="profile_claim",
        entity_id=claim.id,
        action=action,
        before_state={"review_status": before, "field_path": claim.field_path},
        after_state=_claim_audit_state(claim),
    )
    session.flush()
    return claim


def accept_pending_claims(
    session: Session,
    *,
    user_id: uuid.UUID,
    document_id: uuid.UUID | None = None,
    section: str | None = None,
) -> list[ProfileClaim]:
    """Accept every pending claim for the user in a single final approval."""

    filters = _claim_filters(
        user_id=user_id,
        status="pending",
        document_id=document_id,
        section=section,
    )
    claims = list(
        session.scalars(
            select(ProfileClaim)
            .join(CandidateProfile, CandidateProfile.id == ProfileClaim.profile_id)
            .where(*filters)
            .options(*_claim_load_options())
            .order_by(ProfileClaim.created_at, ProfileClaim.id)
            .with_for_update()
        ).all()
    )
    for claim in claims:
        accept_claim(session, claim, user_id=user_id)
    return claims


def edit_claim(
    session: Session,
    claim: ProfileClaim,
    *,
    user_id: uuid.UUID,
    normalized_value: Any,
) -> ProfileClaim:
    if claim.review_status == "rejected":
        raise ClaimReviewError(
            "CLAIM_REJECTED",
            "Rejected claim must be reset before it can be edited",
        )
    before = claim.review_status
    validated = validate_claim_value(claim.field_path, normalized_value)
    claim.normalized_value = validated
    claim.review_status = "edited"
    claim.reviewed_at = utcnow()
    apply_claim(session, claim)
    _supersede_scalar_claims(session, claim, user_id=user_id)
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="profile_claim",
        entity_id=claim.id,
        action="claim.edited",
        before_state={"review_status": before, "field_path": claim.field_path},
        after_state=_claim_audit_state(claim),
    )
    session.flush()
    return claim


def reject_claim(session: Session, claim: ProfileClaim, *, user_id: uuid.UUID) -> ProfileClaim:
    if claim.review_status == "rejected":
        return claim
    before = claim.review_status
    claim.review_status = "rejected"
    claim.reviewed_at = utcnow()
    remove_claim(session, claim)
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="profile_claim",
        entity_id=claim.id,
        action="claim.rejected",
        before_state={"review_status": before, "field_path": claim.field_path},
        after_state=_claim_audit_state(claim),
    )
    session.flush()
    return claim


def reset_claim(session: Session, claim: ProfileClaim, *, user_id: uuid.UUID) -> ProfileClaim:
    if claim.review_status == "pending":
        return claim
    before = claim.review_status
    claim.review_status = "pending"
    claim.reviewed_at = None
    remove_claim(session, claim)
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="profile_claim",
        entity_id=claim.id,
        action="claim.reset",
        before_state={"review_status": before, "field_path": claim.field_path},
        after_state=_claim_audit_state(claim),
    )
    session.flush()
    return claim


def add_manual_claim(
    session: Session,
    *,
    user_id: uuid.UUID,
    field_path: str,
    normalized_value: Any,
    raw_value: str | None = None,
) -> ProfileClaim:
    validated = validate_claim_value(field_path, normalized_value)
    profile = session.scalar(
        select(CandidateProfile).where(CandidateProfile.user_id == user_id)
    )
    if profile is None:
        profile = CandidateProfile(user_id=user_id)
        session.add(profile)
        session.flush()
    now = utcnow()
    claim = ProfileClaim(
        profile_id=profile.id,
        document_id=None,
        document_block_id=None,
        field_path=field_path,
        raw_value=clean_text(raw_value, max_length=4000) or None,
        normalized_value=validated,
        method="manual",
        extractor_version="manual-v1",
        confidence=None,
        review_status="accepted",
        reviewed_at=now,
    )
    session.add(claim)
    session.flush()
    apply_claim(session, claim)
    _supersede_scalar_claims(session, claim, user_id=user_id)
    add_audit_event(
        session,
        user_id=user_id,
        actor="user",
        entity_type="profile_claim",
        entity_id=claim.id,
        action="claim.manual_added",
        after_state=_claim_audit_state(claim),
    )
    session.flush()
    return claim


def remove_document_claims(session: Session, document: Document) -> int:
    """Detach canonical projections for every claim sourced from a document."""

    claims = session.scalars(
        select(ProfileClaim).where(ProfileClaim.document_id == document.id)
    ).all()
    claim_ids = frozenset(claim.id for claim in claims)
    for claim in claims:
        remove_claim(session, claim, exclude_claim_ids=claim_ids)
    session.flush()
    return len(claims)


def store_extracted_claims(
    session: Session,
    *,
    document: Document,
    block_rows: list[tuple[DocumentBlock, int]],
) -> dict:
    """Run the deterministic extractor on persisted evidence blocks.

    Pending proposals from a previous extraction of the same document are
    replaced atomically; reviewed claims are never deleted.
    """

    evidence_blocks = [
        EvidenceBlock(
            id=block.id,
            page_number=page_number,
            block_index=block.block_index,
            kind=block.kind,
            source=block.source,
            text=block.text,
            confidence=block.confidence,
        )
        for block, page_number in block_rows
    ]
    result = extract_cv_claims(evidence_blocks)
    session.execute(
        delete(ProfileClaim).where(
            ProfileClaim.document_id == document.id,
            ProfileClaim.review_status == "pending",
        )
    )
    session.flush()
    proposed = 0
    for item in result.claims:
        claim = ProfileClaim(
            profile_id=document.profile_id,
            document_id=document.id,
            document_block_id=item.evidence_block_id,
            field_path=item.field_path,
            raw_value=item.raw_value,
            normalized_value=item.normalized_value,
            method=item.method or EXTRACTOR_METHOD,
            extractor_version=EXTRACTOR_VERSION,
            confidence=item.confidence,
            review_status="pending",
        )
        session.add(claim)
        proposed += 1
    summary = {
        "proposed": proposed,
        "sections_found": list(result.sections_found),
        "warnings": list(result.warnings),
        "extractor_version": EXTRACTOR_VERSION,
    }
    add_audit_event(
        session,
        user_id=None,
        actor="worker",
        entity_type="document",
        entity_id=document.id,
        action="claims.proposed",
        after_state={
            "document_id": str(document.id),
            "profile_id": str(document.profile_id),
            "proposed": proposed,
            "sections_found": list(result.sections_found),
            "extractor_version": EXTRACTOR_VERSION,
        },
    )
    session.flush()
    return summary


def _canonical_rows(session: Session, model: type, profile_id: uuid.UUID) -> list[Any]:
    return list(
        session.scalars(
            select(model)
            .where(model.profile_id == profile_id)
            .options(selectinload(model.claim))
            .order_by(model.created_at, model.id)
        ).all()
    )


def _entry_dict(row: Any, fields: tuple[str, ...]) -> dict:
    claim = row.claim
    normalized = getattr(claim, "normalized_value", None) or {}
    data = {
        "id": str(row.id),
        "claim_id": str(row.claim_id),
        "method": getattr(claim, "method", None),
        "is_manual": getattr(claim, "method", None) == "manual",
        "warnings": list(normalized.get("warnings", []))
        if isinstance(normalized.get("warnings", []), list)
        else [],
    }
    for field in fields:
        value = getattr(row, field)
        if field in {"start_year", "start_month", "end_year", "end_month", "issued_year", "issued_month"}:
            data[field] = value
        elif field in {"is_current"}:
            data[field] = value
        else:
            data[field] = value
    return data


def profile_dict(session: Session, *, user_id: uuid.UUID) -> dict:
    profile = session.scalar(
        select(CandidateProfile).where(CandidateProfile.user_id == user_id)
    )
    if profile is None:
        return {
            "profile": {
                "id": None,
                "user_id": str(user_id),
                "full_name": None,
                "headline": None,
                "email": None,
                "phone": None,
                "location": None,
                "summary": None,
                "row_version": 0,
                "updated_at": None,
            },
            "field_sources": {},
            "experiences": [],
            "educations": [],
            "projects": [],
            "certifications": [],
            "skills": [],
            "links": [],
            "pending_claims": 0,
        }
    links = session.scalars(
        select(ProfileFieldClaim).where(ProfileFieldClaim.profile_id == profile.id)
    ).all()
    field_sources = {link.field_path: str(link.claim_id) for link in links}

    experiences = _canonical_rows(session, Experience, profile.id)
    educations = _canonical_rows(session, Education, profile.id)
    projects = _canonical_rows(session, Project, profile.id)
    certifications = _canonical_rows(session, Certification, profile.id)
    skills = _canonical_rows(session, Skill, profile.id)
    links_rows = _canonical_rows(session, Link, profile.id)
    pending = session.scalar(
        select(func.count())
        .select_from(ProfileClaim)
        .where(
            ProfileClaim.profile_id == profile.id,
            ProfileClaim.review_status == "pending",
        )
    )
    return {
        "profile": {
            "id": str(profile.id),
            "user_id": str(profile.user_id),
            "full_name": profile.full_name,
            "headline": profile.headline,
            "email": profile.email,
            "phone": profile.phone,
            "location": profile.location,
            "summary": profile.summary,
            "row_version": profile.row_version,
            "updated_at": _iso(profile.updated_at),
        },
        "field_sources": field_sources,
        "experiences": [
            _entry_dict(row, ENTRY_FIELDS["experience.entry"]) for row in experiences
        ],
        "educations": [
            _entry_dict(row, ENTRY_FIELDS["education.entry"]) for row in educations
        ],
        "projects": [_entry_dict(row, ENTRY_FIELDS["project.entry"]) for row in projects],
        "certifications": [
            _entry_dict(row, ENTRY_FIELDS["certification.entry"]) for row in certifications
        ],
        "skills": [_entry_dict(row, ENTRY_FIELDS["skill.entry"]) for row in skills],
        "links": [_entry_dict(row, ENTRY_FIELDS["link.entry"]) for row in links_rows],
        "pending_claims": int(pending or 0),
    }


__all__ = [
    "CANONICAL_STATUSES",
    "CLAIM_SECTIONS",
    "ClaimReviewError",
    "REVIEW_STATUSES",
    "accept_claim",
    "accept_pending_claims",
    "add_manual_claim",
    "apply_claim",
    "claim_dict",
    "claim_queue_counts",
    "edit_claim",
    "get_owned_claim",
    "list_owned_claims",
    "profile_dict",
    "reject_claim",
    "remove_claim",
    "remove_document_claims",
    "reset_claim",
    "store_extracted_claims",
]
