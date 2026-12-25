"""JSON serialization for adapter results passed from the job child process."""

from __future__ import annotations

from typing import Any

from ocr_adapter import (
    PIPELINE_VERSION,
    DocumentBlock,
    DocumentPage,
    DocumentProcessingResult,
    DocumentType,
    ResultStatus,
    SourceSpan,
)


def result_to_dict(result: DocumentProcessingResult) -> dict[str, Any]:
    pages: list[dict[str, Any]] = []
    for page in result.pages:
        blocks: list[dict[str, Any]] = []
        for block in page.blocks:
            blocks.append(
                {
                    "text": block.text,
                    "kind": block.kind,
                    "source": block.source,
                    "confidence": block.confidence,
                    "bbox": list(block.bbox) if block.bbox is not None else None,
                    "char_start": block.span.char_start,
                    "char_end": block.span.char_end,
                }
            )
        pages.append(
            {
                "number": page.number,
                "width": page.width,
                "height": page.height,
                "text_origin": page.text_origin,
                "confidence": page.confidence,
                "confidence_scope": page.confidence_scope,
                "blocks": blocks,
            }
        )
    return {
        "source_sha256": result.source_sha256,
        "size_bytes": result.size_bytes,
        "mime_type": result.mime_type,
        "document_type": result.document_type.value,
        "status": result.status.value,
        "engine": result.engine,
        "pipeline_version": result.pipeline_version,
        "warnings": list(result.warnings),
        "error_code": result.error_code,
        "error_message": result.error_message,
        "processing_ms": result.processing_ms,
        "pages": pages,
    }


def result_from_dict(data: dict[str, Any]) -> DocumentProcessingResult:
    pages: list[DocumentPage] = []
    for raw_page in data.get("pages", []):
        blocks: list[DocumentBlock] = []
        for index, raw_block in enumerate(raw_page.get("blocks", [])):
            bbox_raw = raw_block.get("bbox")
            bbox = tuple(float(v) for v in bbox_raw) if bbox_raw is not None else None
            if bbox is not None and len(bbox) != 4:
                bbox = None
            blocks.append(
                DocumentBlock(
                    text=str(raw_block.get("text", "")),
                    kind=raw_block.get("kind", "unknown"),
                    source=raw_block.get("source", "text_layer"),
                    confidence=raw_block.get("confidence"),
                    bbox=bbox,  # type: ignore[arg-type]
                    span=SourceSpan(
                        page_number=int(raw_page.get("number", 0)) or None,
                        block_index=index,
                        char_start=raw_block.get("char_start"),
                        char_end=raw_block.get("char_end"),
                    ),
                )
            )
        pages.append(
            DocumentPage(
                number=int(raw_page.get("number", 0)),
                width=raw_page.get("width"),
                height=raw_page.get("height"),
                text_origin=raw_page.get("text_origin", "none"),
                blocks=tuple(blocks),
                confidence=raw_page.get("confidence"),
                confidence_scope=raw_page.get("confidence_scope", "none"),
            )
        )
    return DocumentProcessingResult(
        source_path="",
        source_sha256=str(data.get("source_sha256", "")),
        size_bytes=int(data.get("size_bytes", 0)),
        mime_type=str(data.get("mime_type", "application/octet-stream")),
        document_type=DocumentType(data.get("document_type", "other")),
        status=ResultStatus(data.get("status", "refused")),
        engine=data.get("engine"),
        pipeline_version=data.get("pipeline_version", PIPELINE_VERSION),
        pages=tuple(pages),
        warnings=tuple(data.get("warnings", ())),
        error_code=data.get("error_code"),
        error_message=data.get("error_message"),
        processing_ms=int(data.get("processing_ms", 0)),
    )
