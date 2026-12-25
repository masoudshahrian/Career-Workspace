"""Primary CareerPilot ``DocumentProcessor`` implementation."""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import time
from pathlib import Path
from typing import Any, Callable

from ._internal import AdapterLimits, AdapterRefusal, ProcessedContent
from .contracts import (
    PIPELINE_VERSION,
    DocumentProcessingResult,
    DocumentType,
    ErrorCodes,
    ResultStatus,
)
from .docx import process_docx
from .image import process_image
from .pdf import process_pdf
from .recognizer import Recognizer
from .text import process_text

logger = logging.getLogger(__name__)

PDF_EXTENSION = ".pdf"
DOCX_EXTENSION = ".docx"
TEXT_EXTENSION = ".txt"
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"})
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | {PDF_EXTENSION, DOCX_EXTENSION, TEXT_EXTENSION}

_MIME_BY_EXTENSION = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".bmp": "image/bmp",
    ".webp": "image/webp",
    ".txt": "text/plain",
}


def _mime_for_extension(extension: str, filename: str) -> str:
    if extension in _MIME_BY_EXTENSION:
        return _MIME_BY_EXTENSION[extension]
    guessed, _encoding = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def _hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


class DocumentProcessor:
    """CareerPilot document processor with structured evidence and explicit refusals.

    Expected file-level failures never raise; they return a ``DocumentProcessingResult``
    with ``status=ResultStatus.REFUSED`` and a stable error code.
    """

    def __init__(
        self,
        *,
        ocr_factory: Callable[[], Any] | None = None,
        limits: AdapterLimits | None = None,
        vendor_root: Path | None = None,
    ) -> None:
        self._limits = limits or AdapterLimits()
        self._recognizer = Recognizer(
            ocr_factory=ocr_factory,
            vendor_root=vendor_root,
            limits=self._limits,
        )

    def process(self, file_path: Path, document_type: DocumentType) -> DocumentProcessingResult:
        started = time.perf_counter()
        path = Path(file_path)
        dtype = (
            document_type
            if isinstance(document_type, DocumentType)
            else DocumentType(document_type)
        )
        extension = path.suffix.lower()
        mime_type = _mime_for_extension(extension, path.name)
        source_sha256 = ""
        size_bytes = 0

        def result(
            status: ResultStatus,
            *,
            engine: str | None = None,
            pages: tuple = (),
            warnings: tuple[str, ...] = (),
            error_code: str | None = None,
            error_message: str | None = None,
        ) -> DocumentProcessingResult:
            elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
            return DocumentProcessingResult(
                source_path=str(path),
                source_sha256=source_sha256,
                size_bytes=size_bytes,
                mime_type=mime_type,
                document_type=dtype,
                status=status,
                engine=engine,
                pipeline_version=PIPELINE_VERSION,
                pages=pages,
                warnings=warnings,
                error_code=error_code,
                error_message=error_message,
                processing_ms=elapsed_ms,
            )

        try:
            if not path.exists():
                return result(
                    ResultStatus.REFUSED,
                    error_code=ErrorCodes.FILE_NOT_FOUND,
                    error_message="File does not exist",
                )
            if not path.is_file():
                return result(
                    ResultStatus.REFUSED,
                    error_code=ErrorCodes.UNREADABLE_FILE,
                    error_message="Path is not a regular file",
                )
            size_bytes, source_sha256 = _hash_file(path)
        except OSError as exc:
            return result(
                ResultStatus.REFUSED,
                error_code=ErrorCodes.UNREADABLE_FILE,
                error_message=f"Cannot read file ({type(exc).__name__})",
            )

        if extension not in SUPPORTED_EXTENSIONS:
            return result(
                ResultStatus.REFUSED,
                error_code=ErrorCodes.UNSUPPORTED_FORMAT,
                error_message=f"Unsupported file extension: {extension or '(none)'}",
            )
        if size_bytes == 0:
            return result(
                ResultStatus.REFUSED,
                error_code=ErrorCodes.EMPTY_FILE,
                error_message="File is empty",
            )
        if size_bytes > self._limits.max_file_bytes:
            return result(
                ResultStatus.REFUSED,
                error_code=ErrorCodes.FILE_TOO_LARGE,
                error_message=f"File exceeds size limit ({self._limits.max_file_bytes} bytes)",
            )

        try:
            if extension == PDF_EXTENSION:
                content: ProcessedContent = process_pdf(path, self._limits, self._recognizer)
            elif extension == DOCX_EXTENSION:
                content = process_docx(path, self._limits)
            elif extension == TEXT_EXTENSION:
                content = process_text(path, self._limits)
            else:
                content = process_image(path, self._limits, self._recognizer)
        except AdapterRefusal as exc:
            return result(
                ResultStatus.REFUSED,
                error_code=exc.code,
                error_message=exc.message,
            )
        except Exception as exc:
            # Never put exception text (which may contain document content) in logs/results.
            logger.warning("Unexpected document processing failure: %s", type(exc).__name__)
            return result(
                ResultStatus.REFUSED,
                error_code=ErrorCodes.INTERNAL_ERROR,
                error_message=f"Unexpected processing error ({type(exc).__name__})",
            )

        status = ResultStatus.PARTIAL if content.warnings else ResultStatus.PROCESSED
        return result(
            status,
            engine=content.engine,
            pages=content.pages,
            warnings=content.warnings,
        )
