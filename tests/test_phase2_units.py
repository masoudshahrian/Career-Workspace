from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path

import pytest

from helpers import make_docx, p_text
from ingestion.logging import JsonFormatter
from ingestion.results import result_from_dict, result_to_dict
from ingestion.storage import EmptyUpload, LocalObjectStorage, StorageError, UploadTooLarge
from ingestion.validation import (
    UploadValidationError,
    sanitize_filename,
    validate_content,
    validate_document_type,
    validate_metadata,
)
from ocr_adapter import (
    DocumentBlock,
    DocumentPage,
    DocumentProcessingResult,
    DocumentType,
    ResultStatus,
    SourceSpan,
)
from persistence.security import hash_password, hash_session_token, verify_password


def test_sanitize_filename_removes_paths_controls_and_preserves_extension() -> None:
    assert sanitize_filename("../../evil\x00name.pdf", ".pdf") == "evilname.pdf"
    assert sanitize_filename("C:\\Users\\x\\My CV.PDF", ".pdf") == "My CV.pdf"
    assert sanitize_filename("...", ".docx") == "document.docx"
    assert sanitize_filename("bad<>:\"|?*name.docx", ".docx") == "badname.docx"
    long_name = sanitize_filename("a" * 500 + ".pdf", ".pdf")
    assert len(long_name) <= 184 and long_name.endswith(".pdf")


def test_validate_metadata_and_document_type() -> None:
    name, extension, mime = validate_metadata("cv.pdf", "application/pdf; charset=binary")
    assert name == "cv.pdf" and extension == ".pdf" and mime == "application/pdf"
    name, extension, _mime = validate_metadata("cv.pdf", "application/octet-stream")
    assert name == "cv.pdf" and extension == ".pdf"
    with pytest.raises(UploadValidationError) as exc:
        validate_metadata("payload.exe", "application/octet-stream")
    assert exc.value.code == "UNSUPPORTED_FORMAT" and exc.value.status_code == 415
    with pytest.raises(UploadValidationError) as exc:
        validate_metadata("cv.pdf", "text/plain")
    assert exc.value.code == "MIME_MISMATCH"
    assert validate_document_type(None) == "cv"
    assert validate_document_type("cover_letter") == "cover_letter"
    with pytest.raises(UploadValidationError) as exc:
        validate_document_type("passport")
    assert exc.value.code == "INVALID_DOCUMENT_TYPE"


def test_validate_content_magic_signatures(tmp_path: Path) -> None:
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4\nsynthetic")
    validate_content(pdf, ".pdf")

    bad_pdf = tmp_path / "bad.pdf"
    bad_pdf.write_bytes(b"not a pdf")
    with pytest.raises(UploadValidationError) as exc:
        validate_content(bad_pdf, ".pdf")
    assert exc.value.code == "FORMAT_MISMATCH"

    docx = make_docx(tmp_path / "sample.docx", p_text("Synthetic"))
    validate_content(docx, ".docx")
    not_docx = tmp_path / "not.docx"
    not_docx.write_bytes(b"PK\x03\x04broken")
    with pytest.raises(UploadValidationError):
        validate_content(not_docx, ".docx")
    plain_zip = tmp_path / "plain.docx"
    with zipfile.ZipFile(plain_zip, "w") as archive:
        archive.writestr("hello.txt", "world")
    with pytest.raises(UploadValidationError):
        validate_content(plain_zip, ".docx")

    png = tmp_path / "sample.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\nrest")
    validate_content(png, ".png")
    webp = tmp_path / "sample.webp"
    webp.write_bytes(b"RIFF\x00\x00\x00\x00WEBPrest")
    validate_content(webp, ".webp")


def test_local_storage_roundtrip_limit_and_delete(tmp_path: Path) -> None:
    storage = LocalObjectStorage(tmp_path / "storage")
    stored = storage.save_stream(io.BytesIO(b"hello world"), extension=".pdf", max_bytes=100)
    assert stored.size_bytes == 11
    assert stored.storage_key.endswith(".pdf")
    assert stored.path.read_bytes() == b"hello world"
    assert storage.path_for(stored.storage_key) == stored.path
    assert storage.delete(stored.storage_key) is True
    assert not stored.path.exists()
    assert storage.delete(stored.storage_key) is False

    with pytest.raises(UploadTooLarge):
        storage.save_stream(io.BytesIO(b"x" * 101), extension=".pdf", max_bytes=100)
    with pytest.raises(EmptyUpload):
        storage.save_stream(io.BytesIO(b""), extension=".pdf", max_bytes=100)
    with pytest.raises(StorageError):
        storage.path_for("../outside.pdf")
    assert list((storage.root / ".tmp").iterdir()) == []


def test_password_hashing_and_session_tokens() -> None:
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("scrypt$")
    assert "correct horse battery staple" not in encoded
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong password", encoded)
    assert not verify_password("x", "not-a-hash")
    assert hash_password("correct horse battery staple") != encoded
    token = "opaque-token-value"
    assert hash_session_token(token) != token
    assert len(hash_session_token(token)) == 64


def test_result_json_roundtrip() -> None:
    result = DocumentProcessingResult(
        source_path="ignored.pdf",
        source_sha256="a" * 64,
        size_bytes=42,
        mime_type="application/pdf",
        document_type=DocumentType.CV,
        status=ResultStatus.PROCESSED,
        engine="native",
        pages=(
            DocumentPage(
                number=1,
                width=595.0,
                height=842.0,
                text_origin="text_layer",
                confidence=None,
                confidence_scope="none",
                blocks=(
                    DocumentBlock(
                        text="Synthetic line",
                        kind="paragraph",
                        source="text_layer",
                        confidence=None,
                        bbox=(1.0, 2.0, 3.0, 4.0),
                        span=SourceSpan(
                            page_number=1, block_index=0, char_start=0, char_end=14
                        ),
                    ),
                ),
            ),
        ),
        warnings=("UNREADABLE_FILE:page=2",),
        processing_ms=12,
    )
    payload = json.loads(json.dumps(result_to_dict(result)))
    restored = result_from_dict(payload)
    assert restored.source_sha256 == result.source_sha256
    assert restored.status == ResultStatus.PROCESSED
    assert restored.warnings == result.warnings
    assert restored.pages[0].blocks[0].text == "Synthetic line"
    assert restored.pages[0].blocks[0].bbox == (1.0, 2.0, 3.0, 4.0)
    assert restored.pages[0].blocks[0].span.char_end == 14


def test_json_formatter_omits_unapproved_and_document_text_fields() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="careerpilot.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="job_finished",
        args=(),
        exc_info=None,
    )
    record.document_id = "doc-1"
    record.status = "processed"
    record.block_text = "SENSITIVE_CV_TEXT"
    record.text = "SENSITIVE_CV_TEXT"
    line = formatter.format(record)
    payload = json.loads(line)
    assert payload["event"] == "job_finished"
    assert payload["document_id"] == "doc-1"
    assert payload["status"] == "processed"
    assert "SENSITIVE_CV_TEXT" not in line
