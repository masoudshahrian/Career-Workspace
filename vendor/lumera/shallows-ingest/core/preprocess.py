"""Adaptive image preprocessing for the local OCR pipeline.

Every operation in this module is a small, independently testable function.
Nothing here guesses text: preprocessing only proposes candidate images, and
the extractor decides with measurable OCR evidence which candidate to keep.

Reference techniques: grayscale conversion, denoising, contrast enhancement
(CLAHE), Otsu / adaptive / Sauvola binarization, projection-profile deskew,
conservative border cropping and resolution handling.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageFilter, ImageOps


@dataclass
class PreprocessConfig:
    """All tunable parameters of the preprocessing pipeline."""

    # quality thresholds
    low_resolution_min_side: int = 400
    low_contrast_threshold: float = 0.35
    blur_threshold: float = 60.0
    noise_threshold: float = 0.18
    illumination_threshold: float = 0.20

    # resolution handling
    enhanced_upscale_min_side: int = 400
    small_upscale_min_side: int = 700
    upscale_factor: float = 2.0
    max_upscale_dim: int = 2400

    # contrast / denoise
    clahe_clip_limit: float = 2.0
    clahe_tile_grid: tuple[int, int] = (8, 8)
    median_kernel: int = 3
    gaussian_kernel: int = 3
    bilateral_d: int = 5

    # binarization
    adaptive_window_ratio: float = 20.0
    adaptive_C: float = 10.0
    sauvola_k: float = 0.2
    sauvola_window_ratio: float = 20.0

    # geometry
    deskew_max_angle: float = 10.0
    deskew_step: float = 1.0
    deskew_min_angle: float = 0.5
    deskew_min_gain: float = 0.10
    crop_margin: int = 8
    crop_min_saving: float = 0.02

    # candidate limit and OCR confidence gates
    max_candidates: int = 6
    min_ocr_confidence: float = 0.30
    strong_ocr_confidence: float = 0.80


@dataclass
class QualityReport:
    width: int
    height: int
    mean: float
    std: float
    contrast: float
    noise: float
    sharpness: float
    illumination_variation: float
    skew_angle: float
    skew_confidence: float
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _gray_array(image: Image.Image | np.ndarray) -> np.ndarray:
    if isinstance(image, Image.Image):
        rgb = np.asarray(image.convert("RGB"))
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    arr = image
    if arr.ndim == 3:
        return cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    return arr.astype(np.uint8)


def to_gray(image: Image.Image) -> Image.Image:
    """RGB -> grayscale with standard luminance weights (0.299R + 0.587G + 0.114B)."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    gray = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    return Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8))


def denoise(image: Image.Image, method: str = "median", kernel: int = 3,
            bilateral_d: int = 5) -> Image.Image:
    """Denoise while keeping the image mode (L or RGB)."""
    if method not in ("median", "gaussian", "bilateral"):
        raise ValueError(f"unknown denoise method: {method!r}")
    arr = np.asarray(image)
    if arr.ndim == 3:
        arr = arr[..., :3]
    if method == "median":
        out = cv2.medianBlur(arr, int(kernel))
    elif method == "gaussian":
        k = int(kernel) if int(kernel) % 2 == 1 else int(kernel) + 1
        out = cv2.GaussianBlur(arr, (k, k), 0)
    else:
        out = cv2.bilateralFilter(arr, int(bilateral_d), 50, 50)
    if isinstance(image, Image.Image) and image.mode == "L":
        return Image.fromarray(out)
    return Image.fromarray(out)


def apply_clahe(image: Image.Image, clip_limit: float = 2.0,
                tile_grid_size: tuple[int, int] = (8, 8)) -> Image.Image:
    """CLAHE on the grayscale image (handles shadows and uneven lighting)."""
    gray = _gray_array(image)
    clahe = cv2.createCLAHE(clipLimit=float(clip_limit), tileGridSize=tuple(tile_grid_size))
    return Image.fromarray(clahe.apply(gray))


def _auto_odd_window(width: int, height: int, ratio: float, minimum: int = 11) -> int:
    window = max(minimum, int(round(width / max(ratio, 1.0))))
    if window % 2 == 0:
        window += 1
    limit = min(width, height)
    if limit >= 3 and window >= limit:
        window = limit if limit % 2 == 1 else limit - 1
    return max(3, window)


def binarize(image: Image.Image, method: str = "otsu", *,
             block_size: int | None = None, C: float = 10.0,
             sauvola_window: int | None = None, sauvola_k: float = 0.2) -> Image.Image:
    """Binarize a grayscale/colour image with one of the supported methods.

    Methods: ``otsu``, ``adaptive_mean``, ``adaptive_gaussian``, ``sauvola``.
    Returns an ``L`` image with values 0 and 255 (dark text = 0).
    """
    gray = _gray_array(image)
    height, width = gray.shape
    if method == "otsu":
        _, out = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    elif method in ("adaptive_mean", "adaptive_gaussian"):
        block = block_size or _auto_odd_window(width, height, PreprocessConfig().adaptive_window_ratio)
        block = int(block)
        if block % 2 == 0:
            block += 1
        limit = min(width, height)
        if limit > 1 and block > limit:
            block = limit if limit % 2 == 1 else limit - 1
        block = max(3, block)
        adaptive = (cv2.ADAPTIVE_THRESH_MEAN_C if method == "adaptive_mean"
                    else cv2.ADAPTIVE_THRESH_GAUSSIAN_C)
        out = cv2.adaptiveThreshold(gray, 255, adaptive, cv2.THRESH_BINARY, block, float(C))
    elif method == "sauvola":
        from skimage.filters import threshold_sauvola

        window = sauvola_window or _auto_odd_window(
            width, height, PreprocessConfig().sauvola_window_ratio, minimum=15
        )
        threshold = threshold_sauvola(gray, window_size=int(window), k=float(sauvola_k), r=128.0)
        out = np.where(gray > threshold, 255, 0).astype(np.uint8)
    else:
        raise ValueError(f"unknown binarization method: {method!r}")
    return Image.fromarray(out)


def upscale(image: Image.Image, factor: float = 2.0, max_dim: int = 2400) -> Image.Image:
    """Controlled upscaling for images whose characters are too small."""
    width, height = image.size
    largest = max(width, height)
    if largest <= 0:
        return image
    limit_factor = max_dim / largest if largest * factor > max_dim else factor
    if limit_factor <= 1.0:
        return image
    new_size = (max(1, round(width * limit_factor)), max(1, round(height * limit_factor)))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def unsharp(image: Image.Image, radius: float = 2.0, percent: int = 150,
            threshold: int = 3) -> Image.Image:
    return image.filter(ImageFilter.UnsharpMask(radius=radius, percent=percent, threshold=threshold))


def enhance_gray(image: Image.Image, config: PreprocessConfig | None = None) -> Image.Image:
    """Grayscale + auto-contrast + (if small) upscale + mild sharpening."""
    config = config or PreprocessConfig()
    gray = ImageOps.autocontrast(to_gray(image), cutoff=1)
    if min(gray.size) < config.enhanced_upscale_min_side:
        gray = upscale(gray, factor=config.upscale_factor, max_dim=config.max_upscale_dim)
    return unsharp(gray)


def estimate_noise(gray: np.ndarray) -> float:
    """Robust high-frequency noise estimate (75th percentile of median-filter residual)."""
    residual = gray.astype(np.float32) - cv2.medianBlur(gray, 3).astype(np.float32)
    deviation = np.abs(residual - np.median(residual))
    return float(np.percentile(deviation, 95)) * 1.4826 / 255.0


def estimate_sharpness(gray: np.ndarray) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def estimate_illumination(gray: np.ndarray) -> float:
    height, width = gray.shape
    mid_h, mid_w = height // 2, width // 2
    quadrants = [
        gray[:mid_h, :mid_w], gray[:mid_h, mid_w:],
        gray[mid_h:, :mid_w], gray[mid_h:, mid_w:],
    ]
    means = [float(q.mean()) for q in quadrants if q.size]
    return (max(means) - min(means)) / 255.0 if means else 0.0


def detect_skew(image: Image.Image, max_angle: float = 10.0, step: float = 1.0,
                min_angle: float = 0.5, min_gain: float = 0.10) -> tuple[float, float]:
    """Estimate a small skew angle by projection-profile analysis.

    Returns ``(angle, confidence)`` where angle is the rotation to apply
    (positive = counter-clockwise). Returns ``(0.0, 0.0)`` when the image
    already looks aligned or the gain is not convincing.
    """
    gray = _gray_array(image)
    height, width = gray.shape
    if min(height, width) < 30:
        return 0.0, 0.0
    scale = min(1.0, 800.0 / max(height, width))
    if scale < 1.0:
        gray = cv2.resize(gray, (max(1, int(width * scale)), max(1, int(height * scale))),
                          interpolation=cv2.INTER_AREA)
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    bh, bw = binary.shape
    my, mx = max(1, int(bh * 0.02)), max(1, int(bw * 0.02))
    if bh - 2 * my < 10 or bw - 2 * mx < 10:
        return 0.0, 0.0
    binary = binary[my:bh - my, mx:bw - mx]

    def profile_score(angle: float) -> float:
        if abs(angle) < 1e-9:
            rotated = binary
        else:
            center = (binary.shape[1] / 2.0, binary.shape[0] / 2.0)
            matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
            rotated = cv2.warpAffine(binary, matrix, (binary.shape[1], binary.shape[0]),
                                     flags=cv2.INTER_NEAREST, borderValue=0)
        profile = rotated.sum(axis=1, dtype=np.float64)
        return float(np.var(profile))

    base = profile_score(0.0)
    best_angle, best_score = 0.0, base
    for angle in np.arange(-max_angle, max_angle + 1e-9, step):
        if abs(angle) < 1e-9:
            continue
        score = profile_score(float(angle))
        if score > best_score:
            best_score, best_angle = score, float(angle)
    if abs(best_angle) < min_angle or base <= 0:
        return 0.0, 0.0
    gain = (best_score - base) / base
    if gain < min_gain:
        return 0.0, 0.0
    return round(best_angle, 2), min(1.0, gain)


def deskew(image: Image.Image, angle: float | None = None,
           config: PreprocessConfig | None = None) -> tuple[Image.Image, float]:
    """Rotate the image to straighten it. Returns ``(new_image, applied_angle)``."""
    config = config or PreprocessConfig()
    if angle is None:
        angle, _confidence = detect_skew(
            image, config.deskew_max_angle, config.deskew_step,
            config.deskew_min_angle, config.deskew_min_gain,
        )
    if abs(angle) < 0.1:
        return image, 0.0
    fill = 255 if image.mode == "L" else (255, 255, 255)
    rotated = image.rotate(float(angle), resample=Image.Resampling.BICUBIC,
                           expand=True, fillcolor=fill)
    return rotated, round(float(angle), 2)


def crop_borders(image: Image.Image, margin: int = 8,
                 min_saving: float = 0.02, threshold: int = 40) -> Image.Image:
    """Conservatively remove uniform scanner/background borders.

    The image is returned unchanged when text touches the edge, when the
    border is not uniform, or when cropping would save almost nothing.
    """
    gray = _gray_array(image)
    height, width = gray.shape
    if height < 20 or width < 20:
        return image
    border = np.concatenate([
        gray[:2, :].ravel(), gray[-2:, :].ravel(),
        gray[:, :2].ravel(), gray[:, -2:].ravel(),
    ]).astype(np.float32)
    background = float(np.median(border))
    mask = np.abs(gray.astype(np.float32) - background) > threshold
    if not mask.any():
        return image
    ys, xs = np.where(mask)
    top, bottom = int(ys.min()), int(ys.max())
    left, right = int(xs.min()), int(xs.max())
    if top <= 2 or left <= 2 or bottom >= height - 3 or right >= width - 3:
        return image  # content near the edge: do not risk cutting text
    new_top, new_bottom = max(0, top - margin), min(height, bottom + margin + 1)
    new_left, new_right = max(0, left - margin), min(width, right + margin + 1)
    new_area = (new_bottom - new_top) * (new_right - new_left)
    if new_area > (1.0 - min_saving) * height * width:
        return image
    return image.crop((new_left, new_top, new_right, new_bottom))


def assess_quality(image: Image.Image, config: PreprocessConfig | None = None) -> QualityReport:
    """Measure image-quality indicators and list the detected problems."""
    config = config or PreprocessConfig()
    rgb = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    height, width = gray.shape
    mean = float(gray.mean())
    std = float(gray.std())
    p5, p95 = np.percentile(gray, [5, 95])
    contrast = float(p95 - p5) / 255.0
    noise = estimate_noise(gray)
    sharpness = estimate_sharpness(gray)
    illumination = estimate_illumination(gray)
    skew_angle, skew_confidence = detect_skew(
        image, config.deskew_max_angle, config.deskew_step,
        config.deskew_min_angle, config.deskew_min_gain,
    )
    issues: list[str] = []
    if min(width, height) < config.low_resolution_min_side:
        issues.append("low_resolution")
    if contrast < config.low_contrast_threshold:
        issues.append("low_contrast")
    if sharpness < config.blur_threshold:
        issues.append("blurry")
    if noise > config.noise_threshold:
        issues.append("noisy")
    if illumination > config.illumination_threshold:
        issues.append("uneven_illumination")
    if abs(skew_angle) >= config.deskew_min_angle:
        issues.append("skewed")
    return QualityReport(
        width=width, height=height, mean=round(mean, 2), std=round(std, 2),
        contrast=round(contrast, 4), noise=round(noise, 4),
        sharpness=round(sharpness, 2), illumination_variation=round(illumination, 4),
        skew_angle=skew_angle, skew_confidence=round(skew_confidence, 3), issues=issues,
    )


@dataclass
class Candidate:
    name: str
    image: Image.Image
    steps: tuple[str, ...] = ()
    params: dict[str, Any] = field(default_factory=dict)


def generate_candidates(image: Image.Image, quality: QualityReport | None = None,
                        config: PreprocessConfig | None = None) -> list[Candidate]:
    """Build a limited, quality-driven list of preprocessing candidates.

    The first three candidates preserve the earlier pipeline order (original,
    enhanced, enhanced+inverted). Further candidates are added only when the
    quality indicators justify them.
    """
    config = config or PreprocessConfig()
    quality = quality or assess_quality(image, config)
    candidates: list[Candidate] = [Candidate("original", image)]
    gray = to_gray(image)
    candidates.append(Candidate("grayscale", gray, ("grayscale",)))

    enhanced = enhance_gray(image, config)
    candidates.append(Candidate("enhanced", enhanced, ("grayscale", "autocontrast", "unsharp")))

    inverted = ImageOps.invert(enhanced)
    candidates.append(Candidate("enhanced, inverted", inverted,
                                ("grayscale", "autocontrast", "unsharp", "inverted")))

    issues = set(quality.issues)

    if "skewed" in issues:
        deskewed, angle = deskew(enhanced, quality.skew_angle, config)
        candidates.append(Candidate("deskewed", deskewed, ("deskew",),
                                    {"angle": angle}))

    if "low_contrast" in issues or "uneven_illumination" in issues:
        candidates.append(Candidate("clahe", apply_clahe(
            gray, config.clahe_clip_limit, config.clahe_tile_grid), ("clahe",)))

    if "noisy" in issues:
        candidates.append(Candidate("denoised", denoise(
            gray, "median", config.median_kernel), ("gray", "median_denoise")))

    if "low_resolution" in issues or min(quality.width, quality.height) < config.small_upscale_min_side:
        candidates.append(Candidate("upscaled", unsharp(upscale(
            gray, config.upscale_factor, config.max_upscale_dim)), ("upscale", "unsharp")))

    if "uneven_illumination" in issues:
        candidates.append(Candidate("adaptive_gaussian", binarize(
            gray, "adaptive_gaussian", C=config.adaptive_C), ("binarize:adaptive_gaussian",)))
    else:
        candidates.append(Candidate("otsu", binarize(gray, "otsu"), ("binarize:otsu",)))

    if "low_contrast" in issues or "noisy" in issues:
        candidates.append(Candidate("sauvola", binarize(
            gray, "sauvola", sauvola_k=config.sauvola_k), ("binarize:sauvola",)))

    # Candidate budget: always keep original, grayscale, enhanced and
    # inverted; then the first adaptive candidates in priority order.
    if len(candidates) > config.max_candidates:
        candidates = candidates[:max(4, config.max_candidates)]
    return candidates
