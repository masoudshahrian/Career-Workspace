"""CareerPilot evidence-bearing document processing contract (Phase 1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Literal, Protocol

PIPELINE_VERSION = "careerpilot-adapter-v1"


class DocumentType(str, Enum):
    CV = "cv"
    COVER_LETTER = "cover_letter"
    OTHER = "other"


class ResultStatus(str, Enum):
    PROCESSED = "processed"  # readable content produced
    PARTIAL = "partial"      # some pages failed or need review
    REFUSED = "refused"      # nothing reliable; no extracted claims allowed


class ErrorCodes:
    """Stable error codes for refused or partially processed documents."""

    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    UNREADABLE_FILE = "UNREADABLE_FILE"
    EMPTY_FILE = "EMPTY_FILE"
    OCR_UNAVAILABLE = "OCR_UNAVAILABLE"
    ENCRYPTED_DOCUMENT = "ENCRYPTED_DOCUMENT"
    IMAGE_ONLY_DOCX = "IMAGE_ONLY_DOCX"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    INTERNAL_ERROR = "INTERNAL_ERROR"


BlockKind = Literal["paragraph", "heading", "list_item", "table_cell", "line", "unknown"]
BlockSource = Literal["text_layer", "docx_native", "image_ocr", "pdf_page_ocr", "manual"]
TextOrigin = Literal["text_layer", "ocr", "native", "none"]
ConfidenceScope = Literal["none", "candidate_mean", "line_mean"]


@dataclass(frozen=True, slots=True)
class SourceSpan:
    page_number: int | None = None      # 1-based for paged formats
    block_index: int | None = None      # 0-based within page/document
    char_start: int | None = None
    char_end: int | None = None


@dataclass(frozen=True, slots=True)
class DocumentBlock:
    text: str
    kind: BlockKind
    source: BlockSource
    confidence: float | None = None     # block/line confidence only when meaningful
    bbox: tuple[float, float, float, float] | None = None
    span: SourceSpan = field(default_factory=SourceSpan)


@dataclass(frozen=True, slots=True)
class DocumentPage:
    number: int                          # 1-based
    width: float | None = None           # PDF points, image pixels, None for DOCX
    height: float | None = None
    text_origin: TextOrigin = "none"
    blocks: tuple[DocumentBlock, ...] = ()
    # Page/candidate-level OCR confidence, never fabricated per block.
    confidence: float | None = None
    confidence_scope: ConfidenceScope = "none"


@dataclass(frozen=True, slots=True)
class DocumentProcessingResult:
    source_path: str
    source_sha256: str
    size_bytes: int
    mime_type: str
    document_type: DocumentType
    status: ResultStatus
    engine: str | None = None            # "tesseract", "easyocr", "native", None
    pipeline_version: str = PIPELINE_VERSION
    pages: tuple[DocumentPage, ...] = ()
    warnings: tuple[str, ...] = ()
    error_code: str | None = None
    error_message: str | None = None
    processing_ms: int = 0


class DocumentProcessor(Protocol):
    def process(self, file_path: Path, document_type: DocumentType) -> DocumentProcessingResult:
        """Return a structured, evidence-bearing result; never guess or raise on file errors."""
        ...
