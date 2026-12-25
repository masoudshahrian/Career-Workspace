"""Image OCR handler using Lumera adaptive preprocessing/gates."""

from __future__ import annotations

from pathlib import Path

from ._internal import AdapterLimits, AdapterRefusal, ProcessedContent, line_blocks
from .contracts import DocumentPage, ErrorCodes
from .recognizer import Recognizer


def process_image(path: Path, limits: AdapterLimits, recognizer: Recognizer) -> ProcessedContent:
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:  # pragma: no cover
        raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "Pillow is not installed") from exc
    try:
        with Image.open(path) as opened:
            opened.load()
            image = ImageOps.exif_transpose(opened)
            if image.mode != "RGB":
                image = image.convert("RGB")
    except Exception as exc:
        raise AdapterRefusal(
            ErrorCodes.UNREADABLE_FILE, f"Cannot decode image ({type(exc).__name__})"
        ) from exc

    width, height = image.size
    if width <= 0 or height <= 0:
        raise AdapterRefusal(ErrorCodes.EMPTY_FILE, "Image has no pixels")
    if width * height > limits.max_image_pixels:
        raise AdapterRefusal(ErrorCodes.FILE_TOO_LARGE, "Image dimensions exceed pixel limit")

    selection = recognizer.recognize(image)
    if selection is None:
        raise AdapterRefusal(
            ErrorCodes.UNREADABLE_FILE, "OCR found no reliable text in image"
        )

    blocks = line_blocks(selection.text, page_number=1, source="image_ocr")
    page = DocumentPage(
        number=1,
        width=float(width),
        height=float(height),
        text_origin="ocr",
        blocks=blocks,
        confidence=selection.confidence,
        confidence_scope="candidate_mean" if selection.confidence is not None else "none",
    )
    return ProcessedContent(pages=(page,), engine=selection.engine)
