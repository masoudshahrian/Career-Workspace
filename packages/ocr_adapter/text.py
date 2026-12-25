"""Plain-text upload extraction (UTF-8/UTF-16/Windows-1256 tolerant)."""

from __future__ import annotations

from pathlib import Path

from ._internal import AdapterLimits, AdapterRefusal, ProcessedContent, line_blocks
from .contracts import DocumentPage, ErrorCodes

_ENCODINGS = ("utf-8-sig", "utf-16", "utf-8", "cp1256", "latin-1")


def _decode(raw: bytes) -> str:
    for encoding in _ENCODINGS:
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        if "\x00" in text:
            continue
        return text
    raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "Text file encoding is not supported")


def process_text(path: Path, limits: AdapterLimits) -> ProcessedContent:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "Cannot read text file") from exc
    if len(raw) > limits.max_file_bytes:
        raise AdapterRefusal(
            ErrorCodes.FILE_TOO_LARGE,
            f"File exceeds size limit ({limits.max_file_bytes} bytes)",
        )
    if not raw.strip():
        raise AdapterRefusal(ErrorCodes.EMPTY_FILE, "Text file is empty")
    text = _decode(raw).strip()
    if not text:
        raise AdapterRefusal(ErrorCodes.EMPTY_FILE, "Text file is empty")
    blocks = line_blocks(text, page_number=1, source="text_layer")
    page = DocumentPage(
        number=1,
        width=None,
        height=None,
        text_origin="native",
        blocks=blocks,
        confidence=None,
        confidence_scope="none",
    )
    return ProcessedContent(pages=(page,), engine="native")
