"""PDF extractor.

For each page:

* if the page has a real text layer, that text is used;
* otherwise the page is rendered to an image and OCR'd (scanned PDFs).

Each page becomes a ``pdf.page_text`` fact plus rule-based numeric claims.
A page with neither text nor readable OCR is recorded as ``pdf.page_unreadable``
instead of being silently skipped.
"""

from __future__ import annotations

from pathlib import Path

from core.errors import EmptyFile, UnreadableFile
from core.models import Fact
from core.ocr import get_default_engine
from extractors.image import read_with_rotations
from extractors.text_patterns import numeric_claims, text_fact

_OCR_DPI = 300


class PdfExtractor:
    name = "pdf"
    extensions = frozenset({".pdf"})

    def __init__(self, ocr_factory=get_default_engine) -> None:
        self._ocr_factory = ocr_factory

    def extract(self, path: Path) -> list[Fact]:
        try:
            import pymupdf
        except ImportError as exc:  # pragma: no cover
            raise UnreadableFile(f"pymupdf not installed: {exc}") from exc
        try:
            doc = pymupdf.open(path)
        except Exception as exc:
            raise UnreadableFile(f"cannot open PDF: {exc}") from exc

        facts: list[Fact] = []
        try:
            ocr = None
            for page_no, page in enumerate(doc, start=1):
                text = (page.get_text() or "").strip()
                origin = "text layer"
                place = f"page {page_no}, {origin}"
                if not text:
                    if ocr is None:
                        ocr = self._ocr_factory()
                    pix = page.get_pixmap(dpi=_OCR_DPI)
                    from PIL import Image
                    import io
                    image = Image.open(io.BytesIO(pix.tobytes("png")))
                    image = image.convert("RGB")
                    # Scanned pages can be sideways too: 0/90/180/270 CCW.
                    text, angle, _confidence = read_with_rotations(ocr, image)
                    rotation = f", rotated {angle} degrees counter-clockwise" if angle else ""
                    origin = f"OCR of page render ({ocr.name}, {_OCR_DPI} dpi{rotation})"
                    place = f"page {page_no}, {origin}"
                if not text:
                    facts.append(Fact(
                        fact="pdf.page_unreadable", value="", status="uncertain",
                        source_file=path.name, source_place=place,
                    ))
                    continue
                facts.append(text_fact(
                    "pdf.page_text", text,
                    source_file=path.name, source_place=place,
                ))
                facts.extend(numeric_claims(
                    text, source_file=path.name, source_place=place,
                ))
        finally:
            doc.close()
        if not facts:
            raise EmptyFile("PDF has no pages with content")
        return facts
