from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from helpers import make_png
from ocr_adapter import DefaultDocumentProcessor, DocumentType, ResultStatus

pytestmark = pytest.mark.skipif(
    os.environ.get("CAREERPILOT_OCR_SMOKE") != "1",
    reason="real Tesseract smoke runs in target container/CI (set CAREERPILOT_OCR_SMOKE=1)",
)


def test_real_tesseract_smoke_on_synthetic_image(tmp_path: Path) -> None:
    assert shutil.which("tesseract"), "tesseract binary must be installed in the target image"
    font_candidates = [
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    font = next((p for p in font_candidates if p.is_file()), None)
    assert font is not None, "DejaVu font must be installed in the target image"

    path = make_png(
        tmp_path / "tesseract_smoke.png",
        size=(1400, 420),
        text="CAREERPILOT SMOKE TEST",
        font_size=72,
        font_path=str(font),
    )

    result = DefaultDocumentProcessor().process(path, DocumentType.CV)

    assert result.status == ResultStatus.PROCESSED
    assert result.engine == "tesseract"
    assert result.pages and result.pages[0].blocks
    page = result.pages[0]
    assert page.text_origin == "ocr"
    assert page.confidence is None or 0.0 <= page.confidence <= 1.0
    assert page.confidence_scope == ("candidate_mean" if page.confidence is not None else "none")
    text = " ".join(block.text for block in page.blocks).upper()
    assert "CAREERPILOT" in text
    assert "SMOKE" in text
