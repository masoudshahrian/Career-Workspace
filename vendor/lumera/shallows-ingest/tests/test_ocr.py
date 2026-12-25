"""Engine selection: fall back when an engine cannot start, refuse when none can."""

from __future__ import annotations

import pytest

from core import ocr
from core.errors import UnreadableFile
from core.ocr import find_tesseract


class _WorkingEngine:
    name = "working"

    def text_from_image(self, image) -> str:  # pragma: no cover - not used
        return ""


def test_falls_back_to_next_engine(monkeypatch):
    def broken():
        raise RuntimeError("binary missing")

    monkeypatch.setattr(ocr, "TesseractOcr", broken)
    monkeypatch.setattr(ocr, "EasyOcr", _WorkingEngine)
    assert ocr.get_default_engine().name == "working"


def test_no_engine_available_raises(monkeypatch):
    def broken():
        raise RuntimeError("binary missing")

    monkeypatch.setattr(ocr, "TesseractOcr", broken)
    monkeypatch.setattr(ocr, "EasyOcr", broken)
    with pytest.raises(UnreadableFile) as excinfo:
        ocr.get_default_engine()
    assert "no OCR engine available" in str(excinfo.value)
    assert "binary missing" in str(excinfo.value)


def test_find_tesseract_env_var_wins():
    env = {"TESSERACT_CMD": r"C:\tools\tesseract.exe"}
    found = find_tesseract(
        env=env, which=lambda _: r"C:\other\tesseract.exe",
        is_file=lambda p: True,
    )
    assert found == r"C:\tools\tesseract.exe"


def test_find_tesseract_uses_path():
    found = find_tesseract(
        env={}, which=lambda _: "/usr/bin/tesseract", is_file=lambda p: p == "/usr/bin/tesseract"
    )
    assert found == "/usr/bin/tesseract"


def test_find_tesseract_skips_missing_candidate():
    found = find_tesseract(
        env={"TESSERACT_CMD": "/gone/tesseract"},
        which=lambda _: "/usr/bin/tesseract",
        is_file=lambda p: p == "/usr/bin/tesseract",
    )
    assert found == "/usr/bin/tesseract"


def test_find_tesseract_none():
    assert find_tesseract(env={}, which=lambda _: None, is_file=lambda _: False) is None
