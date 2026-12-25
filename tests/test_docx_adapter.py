from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from helpers import docx_styles, make_docx, p_text
from ocr_adapter import DefaultDocumentProcessor, DocumentType, ErrorCodes, ResultStatus


@pytest.fixture()
def processor() -> DefaultDocumentProcessor:
    return DefaultDocumentProcessor()


def test_docx_native_blocks_and_metadata(tmp_path: Path, processor: DefaultDocumentProcessor) -> None:
    path = tmp_path / "synthetic_cv.docx"
    body = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Jane Example</w:t></w:r></w:p>'
        + p_text("Software Engineer")
        + p_text("Python and SQL", numbered=True)
        + "<w:tbl><w:tr>"
        + "<w:tc><w:p><w:r><w:t>Example Co</w:t></w:r></w:p></w:tc>"
        + "<w:tc><w:p><w:r><w:t>2020 - 2024</w:t></w:r></w:p></w:tc>"
        + "</w:tr></w:tbl>"
    )
    make_docx(path, body, styles_xml=docx_styles())
    expected_sha = hashlib.sha256(path.read_bytes()).hexdigest()

    result = processor.process(path, DocumentType.CV)

    assert result.status == ResultStatus.PROCESSED
    assert result.engine == "native"
    assert result.source_sha256 == expected_sha
    assert result.size_bytes == path.stat().st_size
    assert result.mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert result.document_type == DocumentType.CV
    assert result.error_code is None and result.error_message is None
    assert result.warnings == ()
    assert result.pipeline_version == "careerpilot-adapter-v1"
    assert result.processing_ms >= 0
    assert len(result.pages) == 1

    page = result.pages[0]
    assert page.number == 1
    assert page.text_origin == "native"
    assert page.width is None and page.height is None
    assert page.confidence is None and page.confidence_scope == "none"
    assert [b.text for b in page.blocks] == [
        "Jane Example",
        "Software Engineer",
        "Python and SQL",
        "Example Co",
        "2020 - 2024",
    ]
    assert [b.kind for b in page.blocks] == [
        "heading",
        "paragraph",
        "list_item",
        "table_cell",
        "table_cell",
    ]
    assert all(b.source == "docx_native" for b in page.blocks)
    assert all(b.confidence is None for b in page.blocks)
    for index, block in enumerate(page.blocks):
        assert block.span.page_number == 1
        assert block.span.block_index == index
        assert block.span.char_start is not None and block.span.char_end is not None
        assert block.span.char_end - block.span.char_start == len(block.text)


def test_empty_docx_is_refused(tmp_path: Path, processor: DefaultDocumentProcessor) -> None:
    path = make_docx(tmp_path / "empty.docx", "<w:p/>")
    result = processor.process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.EMPTY_FILE
    assert result.pages == ()
    assert result.source_sha256


def test_image_only_docx_is_refused_explicitly(
    tmp_path: Path, processor: DefaultDocumentProcessor
) -> None:
    path = make_docx(tmp_path / "image_only.docx", "<w:p/>", media=True)
    result = processor.process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.IMAGE_ONLY_DOCX


def test_corrupt_docx_is_refused(tmp_path: Path, processor: DefaultDocumentProcessor) -> None:
    path = tmp_path / "corrupt.docx"
    path.write_bytes(b"this is definitely not a zip package")
    result = processor.process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.UNREADABLE_FILE


def test_encrypted_or_legacy_ole_docx_is_refused(
    tmp_path: Path, processor: DefaultDocumentProcessor
) -> None:
    path = tmp_path / "encrypted.docx"
    path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    result = processor.process(path, DocumentType.CV)
    assert result.status == ResultStatus.REFUSED
    assert result.error_code == ErrorCodes.ENCRYPTED_DOCUMENT
