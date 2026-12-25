"""Owned-document queries and API serializers (metadata only in logs/audit)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .models import (
    CandidateProfile,
    Document,
    DocumentBlock,
    DocumentPage,
    ProcessingRun,
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def get_or_create_profile(session: Session, user_id: uuid.UUID) -> CandidateProfile:
    profile = session.scalar(
        select(CandidateProfile).where(CandidateProfile.user_id == user_id)
    )
    if profile is None:
        profile = CandidateProfile(user_id=user_id)
        session.add(profile)
        session.flush()
    return profile


def run_summary(run: ProcessingRun | None) -> dict | None:
    if run is None:
        return None
    metrics = run.metrics or {}
    claims = metrics.get("claims") if isinstance(metrics.get("claims"), dict) else {}
    return {
        "id": str(run.id),
        "pipeline_version": run.pipeline_version,
        "status": run.status,
        "attempts": run.attempts,
        "max_attempts": run.max_attempts,
        "engine": run.engine,
        "error_code": run.error_code,
        "error_message": run.error_message,
        "queued_at": _iso(run.queued_at),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "processing_ms": run.processing_ms,
        "metrics": {
            "warnings": list(metrics.get("warnings", [])),
            "page_count": int(metrics.get("page_count", 0) or 0),
            "block_count": int(metrics.get("block_count", 0) or 0),
            "text_origins": dict(metrics.get("text_origins", {}) or {}),
            "dead_letter": bool(metrics.get("dead_letter", False)),
            "last_error": metrics.get("last_error"),
            "claims_proposed": int(claims.get("proposed", 0) or 0),
            "extraction_warnings": list(claims.get("warnings", [])),
        },
    }


def _latest_run(document: Document) -> ProcessingRun | None:
    if not document.runs:
        return None
    return max(document.runs, key=lambda run: (run.queued_at, str(run.id)))


def document_summary(document: Document) -> dict:
    latest = _latest_run(document)
    run_data = run_summary(latest)
    page_count = run_data["metrics"]["page_count"] if run_data else 0
    block_count = run_data["metrics"]["block_count"] if run_data else 0
    return {
        "id": str(document.id),
        "document_type": document.document_type,
        "original_filename": document.original_filename,
        "mime_type": document.mime_type,
        "size_bytes": document.size_bytes,
        "sha256": document.sha256,
        "status": document.status,
        "uploaded_at": _iso(document.uploaded_at),
        "updated_at": _iso(document.updated_at),
        "latest_run": run_data,
        "page_count": page_count,
        "block_count": block_count,
    }


def _block_dict(block: DocumentBlock) -> dict:
    bbox = None
    if None not in (block.x0, block.y0, block.x1, block.y1):
        bbox = [block.x0, block.y0, block.x1, block.y1]
    return {
        "block_index": block.block_index,
        "kind": block.kind,
        "source": block.source,
        "text": block.text,
        "confidence": block.confidence,
        "bbox": bbox,
        "char_start": block.char_start,
        "char_end": block.char_end,
    }


def document_detail(document: Document) -> dict:
    data = document_summary(document)
    latest = _latest_run(document)
    pages: list[dict] = []
    if latest is not None:
        for page in sorted(latest.pages, key=lambda item: item.page_number):
            pages.append(
                {
                    "page_number": page.page_number,
                    "width_pt": page.width_pt,
                    "height_pt": page.height_pt,
                    "text_origin": page.text_origin,
                    "confidence": page.confidence,
                    "confidence_scope": page.confidence_scope,
                    "blocks": [
                        _block_dict(block)
                        for block in sorted(page.blocks, key=lambda item: item.block_index)
                    ],
                }
            )
    data["pages"] = pages
    return data


def get_owned_document(
    session: Session,
    *,
    user_id: uuid.UUID,
    document_id: uuid.UUID,
    with_evidence: bool = False,
    for_update: bool = False,
) -> Document | None:
    statement = (
        select(Document)
        .join(CandidateProfile, CandidateProfile.id == Document.profile_id)
        .where(CandidateProfile.user_id == user_id, Document.id == document_id)
    )
    if with_evidence:
        statement = statement.options(
            selectinload(Document.runs)
            .selectinload(ProcessingRun.pages)
            .selectinload(DocumentPage.blocks)
        )
    else:
        statement = statement.options(selectinload(Document.runs))
    if for_update:
        statement = statement.with_for_update()
    return session.scalar(statement)


def list_owned_documents(session: Session, *, user_id: uuid.UUID) -> list[Document]:
    return list(
        session.scalars(
            select(Document)
            .join(CandidateProfile, CandidateProfile.id == Document.profile_id)
            .where(CandidateProfile.user_id == user_id)
            .options(selectinload(Document.runs))
            .order_by(Document.uploaded_at.desc(), Document.id.desc())
        ).all()
    )


def find_duplicate_document(
    session: Session,
    *,
    profile_id: uuid.UUID,
    sha256: str,
    exclude_document_id: uuid.UUID,
) -> uuid.UUID | None:
    return session.scalar(
        select(Document.id)
        .where(
            Document.profile_id == profile_id,
            Document.sha256 == sha256,
            Document.id != exclude_document_id,
        )
        .order_by(Document.uploaded_at.desc())
        .limit(1)
    )
