"""Upload metadata and content-magic validation for Phase 2 ingestion."""

from __future__ import annotations

import re
import unicodedata
import zipfile
from pathlib import Path

ALLOWED_EXTENSIONS: dict[str, str] = {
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
DOCUMENT_TYPES = frozenset({"cv", "cover_letter", "other"})
_GENERIC_UPLOAD_TYPES = frozenset({"", "application/octet-stream"})


class UploadValidationError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def sanitize_filename(filename: str | None, extension: str) -> str:
    raw = (filename or "").replace("\\", "/")
    base = raw.rsplit("/", 1)[-1]
    base = unicodedata.normalize("NFKC", base)
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*')
    base = re.sub(r"\s+", " ", base).strip().strip(".").strip()
    path = Path(base)
    stem = path.stem if path.suffix.lower() == extension else base
    if not stem:
        stem = "document"
    stem = stem[:180].rstrip(" .")
    if not stem:
        stem = "document"
    return f"{stem}{extension}"


def validate_metadata(
    filename: str | None, declared_content_type: str | None
) -> tuple[str, str, str]:
    raw_name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    extension = Path(raw_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise UploadValidationError(
            415, "UNSUPPORTED_FORMAT", "Unsupported file extension"
        )
    expected_mime = ALLOWED_EXTENSIONS[extension]
    declared = (declared_content_type or "").split(";", 1)[0].strip().lower()
    if declared not in _GENERIC_UPLOAD_TYPES and declared != expected_mime:
        raise UploadValidationError(
            415, "MIME_MISMATCH", "Declared MIME type does not match file extension"
        )
    sanitized = sanitize_filename(raw_name, extension)
    return sanitized, extension, expected_mime


def validate_document_type(document_type: str | None) -> str:
    normalized = (document_type or "cv").strip().lower()
    if normalized not in DOCUMENT_TYPES:
        raise UploadValidationError(
            422, "INVALID_DOCUMENT_TYPE", "document_type must be cv, cover_letter, or other"
        )
    return normalized


def _read_head(path: Path, bytes_count: int = 16) -> bytes:
    with path.open("rb") as handle:
        return handle.read(bytes_count)


def _looks_like_docx(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            return "word/document.xml" in names and "[Content_Types].xml" in names
    except (zipfile.BadZipFile, OSError):
        return False


def validate_content(path: Path, extension: str) -> None:
    try:
        head = _read_head(path)
    except OSError as exc:
        raise UploadValidationError(400, "UNREADABLE_FILE", "Uploaded file cannot be read") from exc
    if extension == ".pdf":
        if not head.startswith(b"%PDF-"):
            raise UploadValidationError(415, "FORMAT_MISMATCH", "File content is not a PDF")
        return
    if extension == ".docx":
        if not head.startswith(b"PK\x03\x04") or not _looks_like_docx(path):
            raise UploadValidationError(415, "FORMAT_MISMATCH", "File content is not a DOCX")
        return
    if extension == ".txt":
        return
    signatures = {
        ".jpg": head.startswith(b"\xff\xd8\xff"),
        ".jpeg": head.startswith(b"\xff\xd8\xff"),
        ".png": head.startswith(b"\x89PNG\r\n\x1a\n"),
        ".tif": head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"),
        ".tiff": head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"),
        ".bmp": head.startswith(b"BM"),
        ".webp": len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP",
    }
    if not signatures.get(extension, False):
        raise UploadValidationError(415, "FORMAT_MISMATCH", "File content does not match extension")
