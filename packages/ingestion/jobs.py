"""Durable processing-run lifecycle in PostgreSQL.

Queue messages are only wakeup hints. Every transition is guarded by row locks
and run status checks so duplicate queue messages cannot claim or persist a run twice.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from persistence.models import (
    Document,
    DocumentBlock,
    DocumentPage,
    ProcessingRun,
)

from persistence.auth import add_audit_event
from persistence.review import store_extracted_claims

VALID_TEXT_ORIGINS = frozenset({"text_layer", "ocr", "native", "none"})
VALID_CONFIDENCE_SCOPES = frozenset({"none", "candidate_mean", "line_mean"})
VALID_BLOCK_KINDS = frozenset(
    {"paragraph", "heading", "list_item", "table_cell", "line", "unknown"}
)
VALID_BLOCK_SOURCES = frozenset(
    {"text_layer", "docx_native", "image_ocr", "pdf_page_ocr", "manual"}
)
RESULT_TO_DB = {
    "processed": ("succeeded", "processed"),
    "partial": ("partial", "partial"),
    "refused": ("refused", "refused"),
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ClaimedRun:
    run_id: uuid.UUID
    document_id: uuid.UUID
    storage_key: str
    document_type: str
    attempts: int
    max_attempts: int
    pipeline_version: str


def _clamp_confidence(value: object) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number < 0.0 or number > 1.0:
        return None
    return number


def _clean_text_origin(value: object) -> str:
    return value if isinstance(value, str) and value in VALID_TEXT_ORIGINS else "none"


def _clean_confidence_scope(value: object) -> str:
    return (
        value if isinstance(value, str) and value in VALID_CONFIDENCE_SCOPES else "none"
    )


def _clean_block_kind(value: object) -> str:
    return value if isinstance(value, str) and value in VALID_BLOCK_KINDS else "unknown"


def _clean_block_source(value: object) -> str:
    return (
        value if isinstance(value, str) and value in VALID_BLOCK_SOURCES else "text_layer"
    )


def _merge_metrics(run: ProcessingRun, updates: dict) -> None:
    merged = dict(run.metrics or {})
    merged.update(updates)
    run.metrics = merged


def recover_stale_runs(session: Session, *, stale_seconds: int) -> dict[str, int]:
    """Requeue or fail runs abandoned by a dead/timed-out worker lease."""

    now = utcnow()
    cutoff = now - timedelta(seconds=max(1, stale_seconds))
    runs = session.scalars(
        select(ProcessingRun)
        .join(Document, Document.id == ProcessingRun.document_id)
        .where(
            ProcessingRun.status == "running",
            ProcessingRun.started_at.is_not(None),
            ProcessingRun.started_at < cutoff,
        )
        .with_for_update(skip_locked=True)
    ).all()
    requeued = 0
    failed = 0
    for run in runs:
        document = session.get(Document, run.document_id)
        if document is None:
            continue
        if run.attempts >= run.max_attempts:
            run.status = "failed"
            run.error_code = "WORKER_TIMEOUT"
            run.error_message = "Worker lease expired and max attempts are exhausted"
            run.finished_at = now
            document.status = "failed"
            _merge_metrics(run, {"dead_letter": True, "last_error": "WORKER_TIMEOUT"})
            add_audit_event(
                session,
                user_id=None,
                actor="worker",
                entity_type="processing_run",
                entity_id=run.id,
                action="processing.failed",
                after_state={
                    "document_id": str(document.id),
                    "error_code": run.error_code,
                    "attempts": run.attempts,
                    "max_attempts": run.max_attempts,
                    "reason": "stale_worker_lease",
                },
            )
            failed += 1
        else:
            run.status = "queued"
            run.started_at = None
            run.finished_at = None
            run.queued_at = now
            run.error_code = "WORKER_TIMEOUT"
            run.error_message = "Requeued after stale worker lease"
            document.status = "uploaded"
            add_audit_event(
                session,
                user_id=None,
                actor="worker",
                entity_type="processing_run",
                entity_id=run.id,
                action="processing.recovered",
                after_state={
                    "document_id": str(document.id),
                    "error_code": run.error_code,
                    "attempts": run.attempts,
                    "max_attempts": run.max_attempts,
                },
            )
            requeued += 1
    session.commit()
    return {"requeued": requeued, "failed": failed}


def claim_next_run(session: Session) -> ClaimedRun | None:
    """Atomically claim the oldest due queued run using SKIP LOCKED."""

    now = utcnow()
    for _ in range(50):
        run = session.scalar(
            select(ProcessingRun)
            .join(Document, Document.id == ProcessingRun.document_id)
            .where(
                ProcessingRun.status == "queued",
                ProcessingRun.queued_at <= now,
                Document.status != "deleted",
            )
            .order_by(ProcessingRun.queued_at, ProcessingRun.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run is None:
            session.rollback()
            return None
        document = session.get(Document, run.document_id)
        if document is None:
            run.status = "failed"
            run.error_code = "DOCUMENT_MISSING"
            run.error_message = "Document no longer exists"
            run.finished_at = now
            session.commit()
            continue
        if run.attempts >= run.max_attempts:
            run.status = "failed"
            run.error_code = "MAX_ATTEMPTS_EXHAUSTED"
            run.error_message = "Processing run exhausted its retry limit"
            run.finished_at = now
            document.status = "failed"
            _merge_metrics(run, {"dead_letter": True, "last_error": "MAX_ATTEMPTS_EXHAUSTED"})
            add_audit_event(
                session,
                user_id=None,
                actor="worker",
                entity_type="processing_run",
                entity_id=run.id,
                action="processing.failed",
                after_state={
                    "document_id": str(document.id),
                    "error_code": run.error_code,
                    "attempts": run.attempts,
                    "max_attempts": run.max_attempts,
                },
            )
            session.commit()
            continue
        run.attempts += 1
        run.status = "running"
        run.started_at = now
        run.finished_at = None
        document.status = "processing"
        add_audit_event(
            session,
            user_id=None,
            actor="worker",
            entity_type="processing_run",
            entity_id=run.id,
            action="processing.started",
            after_state={
                "document_id": str(document.id),
                "status": "running",
                "attempts": run.attempts,
                "max_attempts": run.max_attempts,
            },
        )
        session.commit()
        return ClaimedRun(
            run_id=run.id,
            document_id=document.id,
            storage_key=document.storage_key,
            document_type=document.document_type,
            attempts=run.attempts,
            max_attempts=run.max_attempts,
            pipeline_version=run.pipeline_version,
        )
    session.rollback()
    return None


def complete_run(session: Session, run_id: uuid.UUID, result: dict) -> str:
    """Persist pages/blocks atomically and mark a running run terminal."""

    now = utcnow()
    run = session.scalar(
        select(ProcessingRun)
        .where(ProcessingRun.id == run_id)
        .with_for_update()
    )
    if run is None:
        session.rollback()
        return "missing"
    if run.status != "running":
        session.rollback()
        return "ignored"
    document = session.get(Document, run.document_id)
    if document is None:
        session.rollback()
        return "missing"

    result_status = result.get("status")
    if result_status not in RESULT_TO_DB:
        result_status = "refused"
        result = dict(result)
        result["error_code"] = "INTERNAL_ERROR"
        result["error_message"] = "Invalid worker result status"

    source_sha256 = result.get("source_sha256") or ""
    if source_sha256 and source_sha256 != document.sha256:
        run.status = "failed"
        run.error_code = "INTEGRITY_MISMATCH"
        run.error_message = "Processed file hash does not match uploaded document"
        run.finished_at = now
        document.status = "failed"
        _merge_metrics(run, {"dead_letter": True, "last_error": "INTEGRITY_MISMATCH"})
        add_audit_event(
            session,
            user_id=None,
            actor="worker",
            entity_type="processing_run",
            entity_id=run.id,
            action="processing.failed",
            after_state={
                "document_id": str(document.id),
                "error_code": run.error_code,
                "attempts": run.attempts,
                "max_attempts": run.max_attempts,
            },
        )
        session.commit()
        return "failed"

    run_status, document_status = RESULT_TO_DB[result_status]
    run.engine = result.get("engine")
    processing_ms = result.get("processing_ms", 0)
    try:
        run.processing_ms = max(0, int(processing_ms))
    except (TypeError, ValueError):
        run.processing_ms = 0
    run.error_code = result.get("error_code") if result_status == "refused" else None
    run.error_message = (
        str(result.get("error_message", "")).replace("\x00", "")[:2000]
        if result_status == "refused" and result.get("error_message") is not None
        else None
    )
    run.status = run_status
    run.finished_at = now
    document.status = document_status
    if result.get("mime_type"):
        document.mime_type = str(result["mime_type"])[:128]

    warnings = [
        str(item).replace("\x00", "")[:200] for item in result.get("warnings", [])
    ][:100]
    page_count = 0
    block_count = 0
    origin_counts: dict[str, int] = {}
    block_rows: list[tuple[DocumentBlock, int]] = []
    if result_status != "refused":
        for raw_page in result.get("pages", []):
            try:
                page_number = int(raw_page.get("number", 0))
            except (TypeError, ValueError):
                continue
            if page_number <= 0:
                continue
            text_origin = _clean_text_origin(raw_page.get("text_origin"))
            page = DocumentPage(
                document_id=document.id,
                processing_run_id=run.id,
                page_number=page_number,
                width_pt=raw_page.get("width"),
                height_pt=raw_page.get("height"),
                text_origin=text_origin,
                confidence=_clamp_confidence(raw_page.get("confidence")),
                confidence_scope=_clean_confidence_scope(
                    raw_page.get("confidence_scope")
                ),
            )
            session.add(page)
            session.flush()
            origin_counts[text_origin] = origin_counts.get(text_origin, 0) + 1
            page_count += 1
            for index, raw_block in enumerate(raw_page.get("blocks", [])):
                bbox = raw_block.get("bbox")
                x0 = y0 = x1 = y1 = None
                if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                    try:
                        x0, y0, x1, y1 = (float(v) for v in bbox)
                    except (TypeError, ValueError):
                        x0 = y0 = x1 = y1 = None
                block = DocumentBlock(
                    page_id=page.id,
                    block_index=index,
                    kind=_clean_block_kind(raw_block.get("kind")),
                    source=_clean_block_source(raw_block.get("source")),
                    text=str(raw_block.get("text", "")).replace("\x00", ""),
                    confidence=_clamp_confidence(raw_block.get("confidence")),
                    x0=x0,
                    y0=y0,
                    x1=x1,
                    y1=y1,
                    char_start=raw_block.get("char_start"),
                    char_end=raw_block.get("char_end"),
                )
                session.add(block)
                block_rows.append((block, page_number))
                block_count += 1

    extraction_metrics: dict = {
        "proposed": 0,
        "sections_found": [],
        "warnings": [],
        "extractor_version": None,
    }
    if result_status != "refused" and document.document_type == "cv" and block_rows:
        session.flush()
        try:
            with session.begin_nested():
                extraction_metrics = store_extracted_claims(
                    session,
                    document=document,
                    block_rows=block_rows,
                )
        except Exception:  # noqa: BLE001 - keep evidence even if extraction fails
            extraction_metrics = {
                "proposed": 0,
                "sections_found": [],
                "warnings": ["extraction_failed"],
                "extractor_version": None,
            }

    _merge_metrics(
        run,
        {
            "warnings": warnings,
            "page_count": page_count,
            "block_count": block_count,
            "text_origins": origin_counts,
            "mime_type": document.mime_type,
            "dead_letter": False,
            "claims": extraction_metrics,
        },
    )
    add_audit_event(
        session,
        user_id=None,
        actor="worker",
        entity_type="processing_run",
        entity_id=run.id,
        action=(
            "processing.refused"
            if result_status == "refused"
            else "processing.succeeded"
            if result_status == "processed"
            else "processing.partial"
        ),
        after_state={
            "document_id": str(document.id),
            "run_status": run_status,
            "document_status": document_status,
            "engine": run.engine,
            "processing_ms": run.processing_ms,
            "page_count": page_count,
            "block_count": block_count,
            "error_code": run.error_code,
            "warnings": warnings,
        },
    )
    session.commit()
    return document_status


def fail_run(
    session: Session,
    run_id: uuid.UUID,
    *,
    error_code: str,
    error_message: str,
    retryable: bool,
    retry_base_seconds: float,
) -> str:
    """Schedule a retry or mark a run failed (dead-letter) after the retry limit."""

    now = utcnow()
    run = session.scalar(
        select(ProcessingRun)
        .where(ProcessingRun.id == run_id)
        .with_for_update()
    )
    if run is None:
        session.rollback()
        return "missing"
    if run.status != "running":
        session.rollback()
        return "ignored"
    document = session.get(Document, run.document_id)
    if document is None:
        session.rollback()
        return "missing"

    if retryable and run.attempts < run.max_attempts:
        delay = min(300.0, max(0.0, float(retry_base_seconds)) * (2 ** max(0, run.attempts - 1)))
        run.status = "queued"
        run.started_at = None
        run.finished_at = None
        run.queued_at = now + timedelta(seconds=delay)
        run.error_code = error_code
        run.error_message = error_message
        document.status = "uploaded"
        _merge_metrics(run, {"last_error": error_code})
        add_audit_event(
            session,
            user_id=None,
            actor="worker",
            entity_type="processing_run",
            entity_id=run.id,
            action="processing.retry_scheduled",
            after_state={
                "document_id": str(document.id),
                "error_code": error_code,
                "attempts": run.attempts,
                "max_attempts": run.max_attempts,
                "delay_seconds": round(delay, 3),
            },
        )
        session.commit()
        return "requeued"

    run.status = "failed"
    run.error_code = error_code
    run.error_message = error_message
    run.finished_at = now
    document.status = "failed"
    _merge_metrics(run, {"dead_letter": True, "last_error": error_code})
    add_audit_event(
        session,
        user_id=None,
        actor="worker",
        entity_type="processing_run",
        entity_id=run.id,
        action="processing.failed",
        after_state={
            "document_id": str(document.id),
            "error_code": error_code,
            "attempts": run.attempts,
            "max_attempts": run.max_attempts,
            "dead_letter": True,
        },
    )
    session.commit()
    return "failed"
