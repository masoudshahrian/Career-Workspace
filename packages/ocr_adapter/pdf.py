"""PDF extraction: text layer first, adaptive OCR only for image-only pages."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from ._internal import (
    AdapterLimits,
    AdapterRefusal,
    ProcessedContent,
    build_blocks,
    line_blocks,
)
from .contracts import DocumentPage, ErrorCodes
from .recognizer import Recognizer


def _text_layer_blocks(page: Any, page_number: int, fallback_text: str) -> tuple[Any, ...]:
    items: list[tuple[str, str, str, tuple[float, float, float, float] | None]] = []
    try:
        raw_blocks = page.get_text("blocks") or []
    except Exception:
        raw_blocks = []
    for raw in raw_blocks:
        if len(raw) < 7:
            continue
        x0, y0, x1, y1, text, _number, block_type = raw[:7]
        if int(block_type) != 0:
            continue
        cleaned = (text or "").strip()
        if cleaned:
            items.append(
                (
                    cleaned,
                    "paragraph",
                    "text_layer",
                    (float(x0), float(y0), float(x1), float(y1)),
                )
            )
    if not items:
        for line in fallback_text.splitlines():
            cleaned = line.strip()
            if cleaned:
                items.append((cleaned, "line", "text_layer", None))
    return build_blocks(items, page_number=page_number)


def _empty_page(page_number: int, width: float, height: float) -> DocumentPage:
    return DocumentPage(
        number=page_number,
        width=width,
        height=height,
        text_origin="none",
        blocks=(),
        confidence=None,
        confidence_scope="none",
    )


def process_pdf(path: Path, limits: AdapterLimits, recognizer: Recognizer) -> ProcessedContent:
    try:
        import pymupdf
    except ImportError as exc:
        raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "PyMuPDF is not installed") from exc

    try:
        document = pymupdf.open(path)
    except Exception as exc:
        raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "Cannot open PDF") from exc

    try:
        if getattr(document, "needs_pass", False):
            raise AdapterRefusal(
                ErrorCodes.ENCRYPTED_DOCUMENT, "Encrypted PDF is not supported"
            )
        page_count = int(document.page_count)
        if page_count == 0:
            raise AdapterRefusal(ErrorCodes.EMPTY_FILE, "PDF contains no pages")
        if page_count > limits.max_pdf_pages:
            raise AdapterRefusal(
                ErrorCodes.FILE_TOO_LARGE,
                f"PDF exceeds page limit ({limits.max_pdf_pages})",
            )

        from PIL import Image

        pages: list[DocumentPage] = []
        warnings: list[str] = []
        failure_codes: list[str] = []
        any_content = False
        engine_name: str | None = None

        for index in range(page_count):
            page_number = index + 1
            page = document.load_page(index)
            width = float(page.rect.width)
            height = float(page.rect.height)
            text_layer = (page.get_text() or "").strip()
            if text_layer:
                blocks = _text_layer_blocks(page, page_number, text_layer)
                if blocks:
                    pages.append(
                        DocumentPage(
                            number=page_number,
                            width=width,
                            height=height,
                            text_origin="text_layer",
                            blocks=blocks,
                            confidence=None,
                            confidence_scope="none",
                        )
                    )
                    any_content = True
                    continue

            # No usable text layer: render the page and use the OCR gate.
            try:
                pixmap = page.get_pixmap(dpi=limits.pdf_ocr_dpi, alpha=False)
                image = Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("RGB")
                if image.width * image.height > limits.max_image_pixels:
                    raise AdapterRefusal(
                        ErrorCodes.FILE_TOO_LARGE, "Rendered PDF page exceeds pixel limit"
                    )
            except AdapterRefusal as exc:
                pages.append(_empty_page(page_number, width, height))
                warnings.append(f"{exc.code}:page={page_number}")
                failure_codes.append(exc.code)
                continue
            except Exception as exc:
                pages.append(_empty_page(page_number, width, height))
                warnings.append(f"PDF_PAGE_RENDER_FAILED:page={page_number}")
                failure_codes.append("PDF_PAGE_RENDER_FAILED")
                continue

            try:
                selection = recognizer.recognize(image)
            except AdapterRefusal as exc:
                pages.append(_empty_page(page_number, width, height))
                warnings.append(f"{exc.code}:page={page_number}")
                failure_codes.append(exc.code)
                continue

            if selection is None:
                pages.append(_empty_page(page_number, width, height))
                warnings.append(f"{ErrorCodes.UNREADABLE_FILE}:page={page_number}")
                failure_codes.append(ErrorCodes.UNREADABLE_FILE)
                continue

            blocks = line_blocks(selection.text, page_number=page_number, source="pdf_page_ocr")
            pages.append(
                DocumentPage(
                    number=page_number,
                    width=width,
                    height=height,
                    text_origin="ocr",
                    blocks=blocks,
                    confidence=selection.confidence,
                    confidence_scope="candidate_mean" if selection.confidence is not None else "none",
                )
            )
            engine_name = selection.engine
            any_content = True

        if not any_content:
            if failure_codes and all(code == ErrorCodes.OCR_UNAVAILABLE for code in failure_codes):
                raise AdapterRefusal(
                    ErrorCodes.OCR_UNAVAILABLE, "No OCR engine available for scanned PDF pages"
                )
            raise AdapterRefusal(
                ErrorCodes.UNREADABLE_FILE, "No readable text layer or OCR output in PDF"
            )

        return ProcessedContent(
            pages=tuple(pages),
            engine=engine_name or "native",
            warnings=tuple(warnings),
        )
    finally:
        document.close()
