"""OCR abstraction.

Engines are pluggable and tried in order:

1. Tesseract (via ``pytesseract`` + the ``tesseract`` binary) - the engine of
   the target Ubuntu environment (``apt install tesseract-ocr``).
2. EasyOCR (pure-Python models) - used on machines without a Tesseract binary.

If neither is available the file is refused with a clear message; text is
never invented.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Mapping, Protocol

from core.errors import UnreadableFile


class OcrEngine(Protocol):
    name: str

    def text_from_image(self, image) -> str:  # image: PIL.Image.Image
        ...


def find_tesseract(
    *,
    env: Mapping[str, str] | None = None,
    which=shutil.which,
    is_file=os.path.isfile,
) -> str | None:
    """Locate the tesseract binary, or return None.

    Order: ``TESSERACT_CMD`` environment variable, then ``PATH``, then the
    usual Windows install folders (the installer does not add itself to PATH).
    """
    env = os.environ if env is None else env
    candidates: list[str] = []
    if env.get("TESSERACT_CMD"):
        candidates.append(env["TESSERACT_CMD"])
    on_path = which("tesseract")
    if on_path:
        candidates.append(on_path)
    if os.name == "nt":
        for root in (env.get("ProgramFiles"), env.get("ProgramFiles(x86)"),
                     env.get("LOCALAPPDATA")):
            if not root:
                continue
            candidates.append(str(Path(root) / "Tesseract-OCR" / "tesseract.exe"))
            candidates.append(str(Path(root) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))
    for candidate in candidates:
        if is_file(candidate):
            return candidate
    return None


class TesseractOcr:
    name = "tesseract"

    def __init__(self) -> None:
        import pytesseract  # noqa: F401  (import checked here on purpose)

        self._pytesseract = pytesseract
        # The import succeeds even when the binary is missing; probe it now so
        # get_default_engine can fall back to EasyOCR instead of failing later.
        binary = find_tesseract()
        if binary:
            pytesseract.pytesseract.tesseract_cmd = binary
        pytesseract.get_tesseract_version()

    def text_from_image(self, image) -> str:
        return self._pytesseract.image_to_string(image)

    def read_with_confidence(self, image) -> tuple[str, float | None]:
        text = (self._pytesseract.image_to_string(image) or "").strip()
        confidences: list[float] = []
        try:
            data = self._pytesseract.image_to_data(
                image, output_type=self._pytesseract.Output.DICT
            )
            for word, conf in zip(data.get("text", []), data.get("conf", [])):
                if str(word).strip():
                    try:
                        value = float(conf)
                    except (TypeError, ValueError):
                        continue
                    if value >= 0:
                        confidences.append(value / 100.0)
        except Exception:  # pragma: no cover - confidence is optional
            confidences = []
        mean_conf = sum(confidences) / len(confidences) if confidences else None
        return text, mean_conf


class EasyOcr:
    name = "easyocr"

    def __init__(self, languages: tuple[str, ...] = ("en",)) -> None:
        import easyocr

        self._reader = easyocr.Reader(list(languages), verbose=False)

    def text_from_image(self, image) -> str:
        return self.read_with_confidence(image)[0]

    def read_with_confidence(self, image) -> tuple[str, float | None]:
        import numpy as np

        lines = self._reader.readtext(np.array(image), detail=1)
        texts = [str(item[1]) for item in lines if len(item) > 1 and str(item[1]).strip()]
        confidences = [float(item[2]) for item in lines if len(item) > 1 and str(item[1]).strip()]
        text = "\n".join(texts)
        if not confidences:
            return text, None
        # length-weighted mean confidence of the recognised lines
        weights = [max(1, len(t)) for t in texts]
        mean_conf = sum(c * w for c, w in zip(confidences, weights)) / sum(weights)
        return text, mean_conf


def get_default_engine() -> OcrEngine:
    """Return the first OCR engine that actually works, else raise."""
    errors: list[str] = []
    for factory in (TesseractOcr, EasyOcr):
        try:
            return factory()
        except Exception as exc:  # missing binary, missing package, ...
            errors.append(f"{factory.__name__}: {exc.__class__.__name__}: {exc}")
    raise UnreadableFile(
        "no OCR engine available (tried tesseract, easyocr): " + "; ".join(errors)
    )
