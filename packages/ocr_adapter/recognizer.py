"""OCR recognition wrapper around the vendored Lumera preprocess/gate helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

from PIL import Image

from ._internal import AdapterLimits, AdapterRefusal
from .contracts import ErrorCodes
from .vendor import VendorIsolationError, VendorModules, load_vendor

_ROTATIONS = (0, 90, 180, 270)


@dataclass(frozen=True)
class OcrSelection:
    text: str
    engine: str
    confidence: float | None
    candidate: str
    angle: int
    score: float
    attempts: int
    quality_issues: tuple[str, ...]


def call_ocr(engine: Any, image: Image.Image) -> tuple[str, float | None]:
    """Call an engine, using its confidence method when it provides one."""
    reader = getattr(engine, "read_with_confidence", None)
    if callable(reader):
        text, confidence = reader(image)
        return (text or "").strip(), (float(confidence) if confidence is not None else None)
    text = getattr(engine, "text_from_image")(image)
    return (text or "").strip(), None


def _is_strong(text: str, confidence: float | None, config: Any) -> bool:
    if confidence is not None and confidence < config.strong_ocr_confidence:
        return False
    words = re.findall(r"[A-Za-z]{2,}", text)
    return len(text) >= 20 and len(words) >= 3


def recognize_best(engine: Any, image: Image.Image, vendor: VendorModules) -> OcrSelection | None:
    """Select the best reliable OCR candidate using Lumera's no-guess gates."""
    config = vendor.preprocess.PreprocessConfig()
    quality = vendor.preprocess.assess_quality(image, config)
    candidates = vendor.preprocess.generate_candidates(image, quality, config)
    patterns = vendor.text_patterns

    selected: tuple[float, str, float | None, str, int] | None = None
    attempts = 0

    def evaluate(candidate: Any, angle: int) -> bool:
        nonlocal selected, attempts
        rotated = candidate.image if angle == 0 else candidate.image.rotate(angle, expand=True)
        attempts += 1
        text, confidence = call_ocr(engine, rotated)
        if not patterns.is_reliable_text(text, confidence, config.min_ocr_confidence):
            return False
        score = float(patterns.quality_score(text, confidence))
        if selected is None or score > selected[0]:
            selected = (score, text, confidence, str(candidate.name), angle)
        return _is_strong(text, confidence, config)

    stop = False
    for candidate in candidates:
        if evaluate(candidate, 0):
            stop = True
            break
    if selected is None:
        for angle in _ROTATIONS[1:]:
            for candidate in candidates[:2]:  # original and enhanced, as in Lumera
                if evaluate(candidate, angle):
                    stop = True
                    break
            if stop:
                break

    if selected is None:
        return None
    score, text, confidence, candidate_name, angle = selected
    return OcrSelection(
        text=text,
        engine=str(getattr(engine, "name", "unknown")),
        confidence=confidence,
        candidate=candidate_name,
        angle=angle,
        score=score,
        attempts=attempts,
        quality_issues=tuple(quality.issues),
    )


class Recognizer:
    """Lazily resolves the vendored modules and the OCR engine per processor."""

    def __init__(
        self,
        *,
        ocr_factory: Callable[[], Any] | None = None,
        vendor_root: Any = None,
        limits: AdapterLimits | None = None,
    ) -> None:
        self._ocr_factory = ocr_factory
        self._vendor_root = vendor_root
        self._limits = limits or AdapterLimits()
        self._vendor: VendorModules | None = None
        self._engine: Any = None
        self._engine_error: str | None = None

    def _vendor_modules(self) -> VendorModules:
        if self._vendor is None:
            try:
                self._vendor = load_vendor(self._vendor_root)
            except VendorIsolationError as exc:
                raise AdapterRefusal(
                    ErrorCodes.OCR_UNAVAILABLE, "Vendored OCR modules are unavailable"
                ) from exc
        return self._vendor

    def _get_engine(self, vendor: VendorModules) -> Any:
        if self._engine is not None:
            return self._engine
        if self._engine_error is not None:
            raise AdapterRefusal(ErrorCodes.OCR_UNAVAILABLE, self._engine_error)
        try:
            engine = (
                self._ocr_factory()
                if self._ocr_factory is not None
                else vendor.ocr.get_default_engine()
            )
        except Exception as exc:
            self._engine_error = f"No OCR engine available ({type(exc).__name__})"
            raise AdapterRefusal(ErrorCodes.OCR_UNAVAILABLE, self._engine_error) from exc
        if engine is None:
            self._engine_error = "No OCR engine available"
            raise AdapterRefusal(ErrorCodes.OCR_UNAVAILABLE, self._engine_error)
        self._engine = engine
        return engine

    def recognize(self, image: Image.Image) -> OcrSelection | None:
        vendor = self._vendor_modules()
        engine = self._get_engine(vendor)
        try:
            return recognize_best(engine, image, vendor)
        except Exception as exc:
            raise AdapterRefusal(
                ErrorCodes.OCR_UNAVAILABLE,
                f"OCR engine failed during recognition ({type(exc).__name__})",
            ) from exc
