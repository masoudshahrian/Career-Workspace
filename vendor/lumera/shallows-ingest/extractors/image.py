"""Image extractor (JPG/JPEG/PNG/...): local OCR only.

The OCR'd text becomes an ``image.ocr_text`` fact plus numeric claims. A photo
from a phone can be sideways, low-contrast, blurred, noisy or dark-on-light,
so the extractor builds a small, quality-driven set of preprocessing
candidates (see ``core.preprocess``), reads each one with local OCR, and picks
the best result using measurable evidence (text heuristics + OCR confidence).

Every candidate is read in four orientations - 0, 90, 180, 270 degrees
counter-clockwise, always the same direction. If no candidate in any
orientation gives reliable text, the file is refused - the program never
pretends a photo was understood.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from core.errors import UnreadableFile
from core.models import Fact
from core.ocr import get_default_engine
from core.preprocess import (
    Candidate,
    PreprocessConfig,
    QualityReport,
    assess_quality,
    generate_candidates,
)
from extractors.text_patterns import (
    is_reliable_text,
    numeric_claims,
    quality_score,
    text_fact,
)

# Rotation steps tried for every candidate, degrees counter-clockwise.
_ROTATIONS = (0, 90, 180, 270)


def _call_ocr(ocr, image) -> tuple[str, float | None]:
    """Call the engine; use its confidence method when it provides one."""
    reader = getattr(ocr, "read_with_confidence", None)
    if callable(reader):
        text, confidence = reader(image)
        return (text or "").strip(), confidence
    return (ocr.text_from_image(image) or "").strip(), None


def read_with_rotations(ocr, image, min_confidence: float = 0.30) -> tuple[str, int, float | None]:
    """Return ``(text, degrees_counter_clockwise, confidence)`` for the first reliable orientation.

    Tries 0, then 90, 180 and 270 degrees, always in the same direction.
    Returns ``("", 0, None)`` when no orientation is reliable.
    """
    for angle in _ROTATIONS:
        rotated = image if angle == 0 else image.rotate(angle, expand=True)
        text, confidence = _call_ocr(ocr, rotated)
        if is_reliable_text(text, confidence, min_confidence):
            return text, angle, confidence
    return "", 0, None


def _is_strong(text: str, confidence: float | None, config: PreprocessConfig) -> bool:
    """Stop evaluating candidates early when OCR is already clearly good."""
    if confidence is not None and confidence < config.strong_ocr_confidence:
        return False
    words = re.findall(r"[A-Za-z]{2,}", text)
    return len(text) >= 20 and len(words) >= 3


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "candidate"


def _save_diagnostics(
    diagnostics_dir: Path,
    source_path: Path,
    engine_name: str,
    quality: QualityReport,
    candidates: list[Candidate],
    results: list[dict],
    selected: dict | None,
    reason: str = "",
) -> None:
    """Write candidate images and OCR comparison data for inspection (best effort)."""
    try:
        folder = Path(diagnostics_dir) / _slug(source_path.stem)
        folder.mkdir(parents=True, exist_ok=True)
        for index, candidate in enumerate(candidates):
            candidate.image.save(folder / f"cand{index:02d}_{_slug(candidate.name)}.png")
        if selected is not None and selected.get("image") is not None:
            selected["image"].save(folder / "selected.png")
        original_text = results[0]["text"] if results else ""
        (folder / "ocr_original.txt").write_text(original_text, encoding="utf-8")
        (folder / "ocr_selected.txt").write_text(
            selected["text"] if selected else "", encoding="utf-8"
        )
        payload = {
            "source_file": source_path.name,
            "engine": engine_name,
            "quality": quality.to_dict(),
            "candidates": [
                {k: v for k, v in result.items() if k != "image"} for result in results
            ],
            "selected": (
                {k: v for k, v in selected.items() if k != "image"} if selected else None
            ),
            "reason": reason,
        }
        (folder / "ocr_results.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass  # diagnostics are optional and must never break ingestion


class ImageExtractor:
    name = "image"
    extensions = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"})

    def __init__(self, ocr_factory=get_default_engine,
                 diagnostics_dir: Path | None = None,
                 config: PreprocessConfig | None = None) -> None:
        self._ocr_factory = ocr_factory
        self._diagnostics_dir = Path(diagnostics_dir) if diagnostics_dir else None
        self._config = config or PreprocessConfig()

    def extract(self, path: Path) -> list[Fact]:
        try:
            from PIL import Image, ImageOps
        except ImportError as exc:  # pragma: no cover
            raise UnreadableFile(f"Pillow not installed: {exc}") from exc
        try:
            with Image.open(path) as opened:
                opened.load()
                # Phone photos usually store orientation in EXIF, not in pixels.
                image = ImageOps.exif_transpose(opened)
                if image.mode != "RGB":
                    image = image.convert("RGB")
        except Exception as exc:
            raise UnreadableFile(f"cannot open image: {exc.__class__.__name__}: {exc}") from exc

        ocr = self._ocr_factory()
        config = self._config
        quality = assess_quality(image, config)
        candidates = generate_candidates(image, quality, config)

        results: list[dict] = []
        selected: dict | None = None
        stop = False

        def evaluate(candidate: Candidate, angle: int) -> None:
            nonlocal selected, stop
            started = time.perf_counter()
            rotated = candidate.image if angle == 0 else candidate.image.rotate(angle, expand=True)
            text, confidence = _call_ocr(ocr, rotated)
            elapsed = round(time.perf_counter() - started, 3)
            readable = is_reliable_text(text, confidence, config.min_ocr_confidence)
            score = quality_score(text, confidence) if readable else 0.0
            record = {
                "candidate": candidate.name,
                "steps": list(candidate.steps),
                "params": candidate.params,
                "angle": angle,
                "confidence": round(confidence, 4) if confidence is not None else None,
                "score": score,
                "seconds": elapsed,
                "readable": readable,
                "text": text if readable else "",
            }
            results.append(record)
            if readable and (selected is None or score > selected["score"]):
                selected = dict(record)
                selected["image"] = rotated
            if readable and _is_strong(text, confidence, config):
                stop = True

        # Phase 1: every candidate in its own orientation (0 degrees).
        for candidate in candidates:
            evaluate(candidate, 0)
            if stop:
                break

        # Phase 2: only when nothing was readable, rotate the image
        # 90 degrees counter-clockwise, three times, always the same direction.
        # Only the original and the enhanced candidates are rotated to keep
        # batch processing practical; if none of those is readable the file is
        # refused.
        if selected is None:
            rotatable = candidates[:2]
            for angle in _ROTATIONS[1:]:
                for candidate in rotatable:
                    evaluate(candidate, angle)
                    if stop:
                        break
                if stop:
                    break

        if selected is None:
            issues = ", ".join(quality.issues) if quality.issues else "no specific defect detected"
            reason = (
                f"OCR ({ocr.name}) found no reliable text in the image after adaptive "
                f"preprocessing (tried {len(results)} candidate(s) at rotations 0, 90, 180, 270 "
                f"degrees counter-clockwise; quality: {issues})"
            )
            if self._diagnostics_dir:
                _save_diagnostics(self._diagnostics_dir, path, ocr.name, quality,
                                  candidates, results, None, reason=reason)
            raise UnreadableFile(reason)

        if self._diagnostics_dir:
            _save_diagnostics(self._diagnostics_dir, path, ocr.name, quality,
                              candidates, results, selected)

        notes: list[str] = []
        if selected["candidate"] != "original":
            notes.append(selected["candidate"])
        if selected["params"].get("angle"):
            notes.append(f"deskewed {selected['params']['angle']} degrees")
        if selected["angle"]:
            notes.append(f"rotated {selected['angle']} degrees counter-clockwise")
        suffix = (", " + ", ".join(notes)) if notes else ""
        place = f"whole image, OCR ({ocr.name}{suffix})"
        text = selected["text"]
        facts: list[Fact] = [text_fact(
            "image.ocr_text", text, source_file=path.name, source_place=place,
        )]
        facts.extend(numeric_claims(text, source_file=path.name, source_place=place))
        return facts