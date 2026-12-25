"""Internal adapter helpers and Phase 1 safety limits."""

from __future__ import annotations

from dataclasses import dataclass

from .contracts import DocumentBlock, DocumentPage, SourceSpan


@dataclass(frozen=True)
class AdapterLimits:
    """Conservative Phase 1 bounds; full hardening policy belongs to Phase 5."""

    max_file_bytes: int = 50 * 1024 * 1024
    max_pdf_pages: int = 200
    pdf_ocr_dpi: int = 300
    max_image_pixels: int = 40_000_000
    max_docx_xml_bytes: int = 20_000_000


class AdapterRefusal(Exception):
    """Expected file-level failure that maps to status=REFUSED."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ProcessedContent:
    pages: tuple[DocumentPage, ...]
    engine: str
    warnings: tuple[str, ...] = ()


def build_blocks(
    items: list[tuple[str, str, str, tuple[float, float, float, float] | None]],
    *,
    page_number: int,
) -> tuple[DocumentBlock, ...]:
    """Build ordered blocks with deterministic 0-based index and char offsets.

    Each item is ``(text, kind, source, bbox)``. Offsets count flattened block
    text joined by one newline per page.
    """
    blocks: list[DocumentBlock] = []
    cursor = 0
    for index, (text, kind, source, bbox) in enumerate(items):
        start = cursor
        end = start + len(text)
        blocks.append(
            DocumentBlock(
                text=text,
                kind=kind,  # type: ignore[arg-type]
                source=source,  # type: ignore[arg-type]
                confidence=None,
                bbox=bbox,
                span=SourceSpan(
                    page_number=page_number,
                    block_index=index,
                    char_start=start,
                    char_end=end,
                ),
            )
        )
        cursor = end + 1
    return tuple(blocks)


def line_blocks(text: str, *, page_number: int, source: str) -> tuple[DocumentBlock, ...]:
    """One block per non-empty OCR output line, with no per-block confidence."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return build_blocks([(line, "line", source, None) for line in lines], page_number=page_number)
