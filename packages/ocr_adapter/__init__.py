"""CareerPilot OCR adapter package."""

from .contracts import (
    PIPELINE_VERSION,
    DocumentBlock,
    DocumentPage,
    DocumentProcessingResult,
    DocumentProcessor,
    DocumentType,
    ErrorCodes,
    ResultStatus,
    SourceSpan,
)
from .processor import DocumentProcessor as DefaultDocumentProcessor

__all__ = [
    "DefaultDocumentProcessor",
    "DocumentBlock",
    "DocumentPage",
    "DocumentProcessingResult",
    "DocumentProcessor",
    "DocumentType",
    "ErrorCodes",
    "PIPELINE_VERSION",
    "ResultStatus",
    "SourceSpan",
]
