"""Extension -> extractor registry. Unknown extensions are refused."""

from __future__ import annotations

from pathlib import Path

from extractors.base import Extractor
from extractors.chat import ChatExtractor
from extractors.image import ImageExtractor
from extractors.markdown import MarkdownExtractor
from extractors.pdf import PdfExtractor
from extractors.tabular import TabularExtractor
from extractors.xlsx import XlsxExtractor


def default_extractors(**kwargs) -> list[Extractor]:
    """Build the extractor list. ``ocr_factory`` can be injected for tests.

    The OCR engine is created once per run and shared: loading EasyOCR or
    probing Tesseract per file would be slow (and on CPU it is the bulk of the
    run time).
    """
    # The OCR engine is created once per run and shared: loading EasyOCR or
    # probing Tesseract per file would be slow (and on CPU it is the bulk of the
    # run time).
    if "ocr_factory" in kwargs:
        factory = kwargs.pop("ocr_factory")
    else:
        from core.ocr import get_default_engine

        factory = get_default_engine
    diagnostics_dir = kwargs.pop("diagnostics_dir", None)
    preprocess_config = kwargs.pop("preprocess_config", None)
    cache: dict[str, object] = {}

    def shared_ocr():
        if "engine" not in cache:
            cache["engine"] = factory()
        return cache["engine"]

    return [
        TabularExtractor(),
        ChatExtractor(),
        XlsxExtractor(),
        PdfExtractor(ocr_factory=shared_ocr, **kwargs),
        ImageExtractor(
            ocr_factory=shared_ocr,
            diagnostics_dir=diagnostics_dir,
            config=preprocess_config,
        ),
        MarkdownExtractor(),
    ]


class Registry:
    def __init__(self, extractors: list[Extractor]) -> None:
        self._by_ext: dict[str, Extractor] = {}
        for extractor in extractors:
            for ext in extractor.extensions:
                self._by_ext[ext] = extractor

    def for_path(self, path: Path) -> Extractor | None:
        return self._by_ext.get(path.suffix.lower())

    @property
    def extensions(self) -> list[str]:
        return sorted(self._by_ext)
