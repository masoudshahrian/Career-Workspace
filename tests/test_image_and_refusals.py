from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

from helpers import FakeOcr, FakeOcrNoConfidence, make_png
from ocr_adapter import DefaultDocumentProcessor, DocumentType, ErrorCodes, ResultStatus
from ocr_adapter._internal import AdapterLimits
from ocr_adapter.vendor import DEFAULT_VENDOR_ROOT, load_vendor


def test_image_ocr_evidence_and_confidence_scope(tmp_path: Path) -> None:
    path = make_png(tmp_path / "synthetic.png")
    fake = FakeOcr("Jane Example\nSoftware Engineer\nPython and SQL", confidence=0.91)
    result = DefaultDocumentProcessor(ocr_factory=lambda: fake).process(path, DocumentType.CV)

    assert result.status == ResultStatus.PROCESSED
    assert result.engine == "fake-ocr"
    assert result.mime_type == "image/png"
    assert result.source_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result.size_bytes == path.stat().st_size
    assert len(result.pages) == 1
    page = result.pages[0]
    assert page.number == 1
    assert page.text_origin == "ocr"
    assert (page.width, page.height) == (900.0, 300.0)
    assert page.confidence == pytest.approx(0.91)
    assert page.confidence_scope == "candidate_mean"
    assert [b.text for b in page.blocks] == [
        "Jane Example",
        "Software Engineer",
        "Python and SQL",
    ]
    assert all(b.kind == "line" and b.source == "image_ocr" for b in page.blocks)
    assert all(b.confidence is None for b in page.blocks)
    assert [b.span.block_index for b in page.blocks] == [0, 1, 2]


def test_engine_without_confidence_has_none_not_zero(tmp_path: Path) -> None:
    path = make_png(tmp_path / "synthetic_no_conf.png")
    fake = FakeOcrNoConfidence("Jane Example\nSoftware Engineer")
    result = DefaultDocumentProcessor(ocr_factory=lambda: fake).process(path, DocumentType.CV)
    assert result.status == ResultStatus.PROCESSED
    page = result.pages[0]
    assert page.confidence is None
    assert page.confidence_scope == "none"
    assert all(b.confidence is None for b in page.blocks)


def test_unreadable_image_is_refused(tmp_path: Path) -> None:
    path = make_png(tmp_path / "noise.png")
    fake = FakeOcr("x", confidence=0.01)
    result = DefaultDocumentProcessor(ocr_factory=lambda: fake).process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.UNREADABLE_FILE
    assert result.pages == ()
    assert fake.calls >= 1


def test_ocr_engine_runtime_failure_is_refused(tmp_path: Path) -> None:
    path = make_png(tmp_path / "broken_engine.png")

    class BrokenOcr:
        name = "broken"

        def read_with_confidence(self, image):
            raise RuntimeError("engine failed on secret cv text")

    result = DefaultDocumentProcessor(ocr_factory=BrokenOcr).process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.OCR_UNAVAILABLE
    assert "secret cv text" not in (result.error_message or "")


def test_corrupt_image_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\nnot real pixels")
    result = DefaultDocumentProcessor().process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.UNREADABLE_FILE


def test_unsupported_missing_and_empty_files(tmp_path: Path) -> None:
    processor = DefaultDocumentProcessor()

    unsupported = tmp_path / "notes.txt"
    unsupported.write_text("plain text", encoding="utf-8")
    result = processor.process(unsupported, DocumentType.OTHER)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.UNSUPPORTED_FORMAT
    assert result.mime_type == "text/plain"
    assert result.source_sha256 == hashlib.sha256(unsupported.read_bytes()).hexdigest()
    assert result.document_type == DocumentType.OTHER

    missing = processor.process(tmp_path / "missing.pdf", DocumentType.CV)
    assert missing.status == ResultStatus.REFUSED
    assert missing.error_code == ErrorCodes.FILE_NOT_FOUND
    assert missing.source_sha256 == "" and missing.size_bytes == 0

    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    result = processor.process(empty, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.EMPTY_FILE


def test_file_size_limit_still_reports_hash(tmp_path: Path) -> None:
    path = make_png(tmp_path / "small.png")
    limits = AdapterLimits(max_file_bytes=10)
    result = DefaultDocumentProcessor(limits=limits).process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.FILE_TOO_LARGE
    assert result.source_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result.size_bytes == path.stat().st_size


def test_vendor_import_isolation_and_sys_path_cleanup() -> None:
    vendor = load_vendor()
    root = DEFAULT_VENDOR_ROOT.resolve()
    for module in (vendor.preprocess, vendor.text_patterns, vendor.ocr):
        assert root in Path(module.__file__).resolve().parents
    assert str(root) not in sys.path
    packages_dir = Path(__file__).resolve().parents[1] / "packages"
    assert not (packages_dir / "core").exists()
    assert not (packages_dir / "extractors").exists()
    assert not (packages_dir / "ocr_adapter" / "core").exists()
    assert not (packages_dir / "ocr_adapter" / "extractors").exists()
    assert sys.modules["core"].__file__
    assert root in Path(sys.modules["core"].__file__).resolve().parents
    assert root in Path(sys.modules["extractors"].__file__).resolve().parents
