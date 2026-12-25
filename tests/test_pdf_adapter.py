from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from helpers import FakeOcr, make_encrypted_pdf, make_mixed_pdf, make_text_pdf
from ocr_adapter import DefaultDocumentProcessor, DocumentType, ErrorCodes, ResultStatus


def test_born_digital_pdf_text_layer_blocks(tmp_path: Path) -> None:
    path = make_text_pdf(
        tmp_path / "synthetic_cv.pdf",
        ["Jane Example\nSoftware Engineer", "Experience\nExample Co 2020 - 2024"],
    )
    processor = DefaultDocumentProcessor()

    result = processor.process(path, DocumentType.CV)

    assert result.status == ResultStatus.PROCESSED
    assert result.engine == "native"
    assert result.mime_type == "application/pdf"
    assert result.source_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result.error_code is None and result.warnings == ()
    assert [p.number for p in result.pages] == [1, 2]
    for page in result.pages:
        assert page.text_origin == "text_layer"
        assert page.width == pytest.approx(595.0)
        assert page.height == pytest.approx(842.0)
        assert page.confidence is None and page.confidence_scope == "none"
        assert page.blocks
        assert all(b.source == "text_layer" for b in page.blocks)
        assert all(b.confidence is None for b in page.blocks)
        assert all(b.span.page_number == page.number for b in page.blocks)
        assert all(b.bbox is not None for b in page.blocks)
    text_page_1 = "\n".join(b.text for b in result.pages[0].blocks)
    assert "Jane Example" in text_page_1 and "Software Engineer" in text_page_1
    text_page_2 = "\n".join(b.text for b in result.pages[1].blocks)
    assert "Experience" in text_page_2 and "Example Co 2020 - 2024" in text_page_2


def test_scanned_pdf_uses_ocr_with_honest_confidence(tmp_path: Path) -> None:
    path = make_mixed_pdf(tmp_path / "scanned.pdf", text_pages=[], image_pages=1)
    fake = FakeOcr("Jane Example\nSoftware Engineer\nPython and SQL", confidence=0.88)
    processor = DefaultDocumentProcessor(ocr_factory=lambda: fake)

    result = processor.process(path, DocumentType.CV)

    assert result.status == ResultStatus.PROCESSED
    assert result.engine == "fake-ocr"
    assert len(result.pages) == 1
    page = result.pages[0]
    assert page.text_origin == "ocr"
    assert page.confidence == pytest.approx(0.88)
    assert page.confidence_scope == "candidate_mean"
    assert [b.text for b in page.blocks] == [
        "Jane Example",
        "Software Engineer",
        "Python and SQL",
    ]
    assert all(b.kind == "line" and b.source == "pdf_page_ocr" for b in page.blocks)
    # Whole-page/candidate confidence is not fabricated into per-block confidence.
    assert all(b.confidence is None for b in page.blocks)
    assert fake.calls == 1


def test_mixed_pdf_keeps_text_layer_and_ocr_pages(tmp_path: Path) -> None:
    path = make_mixed_pdf(
        tmp_path / "mixed.pdf",
        text_pages=["Readable text layer page"],
        image_pages=1,
    )
    fake = FakeOcr("Scanned page text\nSecond line", confidence=0.9)
    processor = DefaultDocumentProcessor(ocr_factory=lambda: fake)

    result = processor.process(path, DocumentType.CV)

    assert result.status == ResultStatus.PROCESSED
    assert result.engine == "fake-ocr"
    assert [p.text_origin for p in result.pages] == ["text_layer", "ocr"]
    assert result.pages[1].confidence_scope == "candidate_mean"


def test_partial_pdf_when_ocr_unavailable_for_scanned_page(tmp_path: Path) -> None:
    path = make_mixed_pdf(
        tmp_path / "partial.pdf",
        text_pages=["Readable text layer page"],
        image_pages=1,
    )

    def unavailable():
        raise RuntimeError("no OCR engine installed")

    processor = DefaultDocumentProcessor(ocr_factory=unavailable)
    result = processor.process(path, DocumentType.CV)

    assert result.status == ResultStatus.PARTIAL
    assert result.engine == "native"
    assert result.error_code is None
    assert result.warnings == ("OCR_UNAVAILABLE:page=2",)
    assert len(result.pages) == 2
    assert result.pages[0].text_origin == "text_layer" and result.pages[0].blocks
    assert result.pages[1].text_origin == "none" and result.pages[1].blocks == ()


def test_all_scanned_pdf_ocr_unavailable_refused(tmp_path: Path) -> None:
    path = make_mixed_pdf(tmp_path / "scanned_only.pdf", text_pages=[], image_pages=1)
    processor = DefaultDocumentProcessor(ocr_factory=lambda: (_ for _ in ()).throw(RuntimeError("x")))
    result = processor.process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.OCR_UNAVAILABLE
    assert result.pages == ()


def test_unreadable_scanned_pdf_refused_without_guessing(tmp_path: Path) -> None:
    path = make_mixed_pdf(tmp_path / "noise.pdf", text_pages=[], image_pages=1)
    fake = FakeOcr("x", confidence=0.01)
    processor = DefaultDocumentProcessor(ocr_factory=lambda: fake)
    result = processor.process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.UNREADABLE_FILE
    assert result.pages == ()


def test_encrypted_pdf_refused(tmp_path: Path) -> None:
    path = make_encrypted_pdf(tmp_path / "encrypted.pdf")
    result = DefaultDocumentProcessor().process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.ENCRYPTED_DOCUMENT
    assert result.source_sha256


def test_corrupt_and_empty_pdf_refused(tmp_path: Path) -> None:
    processor = DefaultDocumentProcessor()
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"%PDF-1.7\nthis is not a real pdf")
    result = processor.process(corrupt, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.UNREADABLE_FILE

    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    result = processor.process(empty, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.EMPTY_FILE
    assert result.source_sha256 == hashlib.sha256(b"").hexdigest()
