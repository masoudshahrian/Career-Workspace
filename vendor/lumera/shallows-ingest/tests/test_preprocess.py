"""Tests for the adaptive image-preprocessing module (synthetic images only)."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from core.preprocess import (
    PreprocessConfig,
    apply_clahe,
    assess_quality,
    binarize,
    crop_borders,
    denoise,
    deskew,
    detect_skew,
    enhance_gray,
    generate_candidates,
    to_gray,
    unsharp,
    upscale,
)


def _font(size: int = 28):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # older Pillow
        return ImageFont.load_default()


def _text_image(width: int = 800, height: int = 400, text: str = "INVOICE TOTAL $56,238.89",
                background: int = 255, foreground: int = 0) -> Image.Image:
    img = Image.new("RGB", (width, height), (background,) * 3)
    draw = ImageDraw.Draw(img)
    for i, line in enumerate([text, "Line item 1  100.00", "Line item 2  200.00",
                              "Thank you for your business"]):
        draw.text((30, 30 + i * 60), line, fill=(foreground,) * 3, font=_font(28))
    return img


class TestGrayscale:
    def test_luminance_weights_and_mode(self):
        img = Image.new("RGB", (3, 1))
        img.putpixel((0, 0), (255, 0, 0))
        img.putpixel((1, 0), (0, 255, 0))
        img.putpixel((2, 0), (0, 0, 255))
        gray = to_gray(img)
        assert gray.mode == "L"
        red, green, blue = gray.getpixel((0, 0)), gray.getpixel((1, 0)), gray.getpixel((2, 0))
        assert abs(red - 76) <= 2
        assert abs(green - 150) <= 2
        assert abs(blue - 29) <= 2

    def test_original_is_not_modified(self):
        img = _text_image()
        before = np.asarray(img).copy()
        to_gray(img)
        assert np.array_equal(np.asarray(img), before)


class TestDenoise:
    @pytest.mark.parametrize("method", ["median", "gaussian", "bilateral"])
    def test_keeps_size_mode_and_original(self, method):
        img = Image.new("L", (120, 80), 120)
        img.putpixel((60, 40), 255)
        before = np.asarray(img).copy()
        out = denoise(img, method=method)
        assert out.size == img.size
        assert out.mode == img.mode
        assert np.array_equal(np.asarray(img), before)

    def test_median_removes_salt_pepper(self):
        img = Image.new("L", (31, 31), 120)
        img.putpixel((15, 15), 255)
        out = denoise(img, "median", kernel=3)
        assert out.getpixel((15, 15)) == 120

    def test_unknown_method_raises(self):
        with pytest.raises(ValueError):
            denoise(_text_image(), "nope")


class TestContrastAndBinarize:
    def test_clahe_increases_low_contrast(self):
        arr = np.full((100, 100), 120, dtype=np.uint8)
        arr[20:80, 20:80] = 130
        img = Image.fromarray(arr)
        out = apply_clahe(img, clip_limit=2.0, tile_grid_size=(8, 8))
        assert out.mode == "L"
        assert out.size == img.size
        assert np.asarray(out).std() > arr.std()

    @pytest.mark.parametrize("method", ["otsu", "adaptive_mean", "adaptive_gaussian", "sauvola"])
    def test_binarize_outputs_two_values(self, method):
        img = _text_image()
        out = binarize(img, method)
        arr = np.asarray(out)
        assert out.mode == "L"
        assert out.size == img.size
        assert set(np.unique(arr)).issubset({0, 255})
        assert (arr == 0).any() and (arr == 255).any()

    def test_binarize_unknown_raises(self):
        with pytest.raises(ValueError):
            binarize(_text_image(), "nope")


class TestGeometry:
    def test_skew_detected_and_corrected(self):
        straight = _text_image(700, 400)
        skewed = straight.rotate(5, resample=Image.Resampling.BICUBIC,
                                 expand=False, fillcolor=(255, 255, 255))
        angle, confidence = detect_skew(skewed)
        assert abs(abs(angle) - 5.0) <= 1.0
        assert confidence > 0
        corrected, applied = deskew(skewed)
        assert applied == angle
        assert corrected.size != skewed.size or abs(angle) > 0
        # original untouched
        assert skewed.size == (700, 400)

    def test_straight_image_not_rotated(self):
        straight = _text_image(700, 400)
        assert detect_skew(straight)[0] == 0.0
        corrected, applied = deskew(straight)
        assert applied == 0.0
        assert corrected is straight

    def test_crop_borders_removes_uniform_border(self):
        img = Image.new("RGB", (400, 300), "white")
        draw = ImageDraw.Draw(img)
        draw.rectangle([80, 60, 320, 240], fill="black")
        cropped = crop_borders(img, margin=8)
        assert cropped.size[0] < 400 and cropped.size[1] < 300
        assert cropped.size[0] >= 240  # content preserved (+ margins)
        assert img.size == (400, 300)  # original untouched

    def test_crop_borders_does_not_cut_content_near_edge(self):
        img = Image.new("RGB", (200, 100), "white")
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 30, 80, 70], fill="black")
        assert crop_borders(img).size == img.size

    def test_upscale_dimensions_and_cap(self):
        img = Image.new("L", (100, 50), 255)
        out = upscale(img, factor=2.0, max_dim=1000)
        assert out.size == (200, 100)
        capped = upscale(img, factor=20.0, max_dim=500)
        assert max(capped.size) <= 500
        assert img.size == (100, 50)

    def test_unsharp_keeps_dimensions(self):
        img = _text_image(300, 150)
        out = unsharp(img)
        assert out.size == img.size and out.mode == img.mode


class TestQualityAssessment:
    def test_clean_image_has_expected_geometry(self):
        report = assess_quality(_text_image(900, 500))
        assert report.width == 900 and report.height == 500
        assert 0 <= report.contrast <= 1
        assert report.noise >= 0 and report.sharpness >= 0
        assert "low_resolution" not in report.issues
        assert report.to_dict()["width"] == 900

    def test_low_resolution_flagged(self):
        report = assess_quality(_text_image(200, 150))
        assert "low_resolution" in report.issues

    def test_low_contrast_flagged(self):
        arr = np.full((300, 300), 125, dtype=np.uint8)
        arr[100:200, 50:250] = 135
        report = assess_quality(Image.fromarray(arr).convert("RGB"))
        assert "low_contrast" in report.issues

    def test_noisy_image_flagged(self):
        rng = np.random.default_rng(0)
        arr = np.full((300, 300), 200, dtype=np.uint8)
        mask = rng.random((300, 300)) < 0.08
        arr[mask] = 0
        report = assess_quality(Image.fromarray(arr).convert("RGB"))
        assert "noisy" in report.issues

    def test_uneven_illumination_flagged(self):
        arr = np.full((300, 300), 80, dtype=np.uint8)
        arr[:, 150:] = 230
        report = assess_quality(Image.fromarray(arr).convert("RGB"))
        assert "uneven_illumination" in report.issues


class TestCandidateGeneration:
    def test_always_starts_with_original_grayscale_enhanced_inverted(self):
        img = _text_image(900, 500)
        candidates = generate_candidates(img)
        assert [c.name for c in candidates[:4]] == [
            "original", "grayscale", "enhanced", "enhanced, inverted"
        ]
        assert candidates[0].image is img
        assert candidates[1].image.mode == "L"
        assert candidates[2].image.mode == "L"

    def test_candidates_limited_by_budget(self):
        img = _text_image(200, 150)
        config = PreprocessConfig(max_candidates=4)
        candidates = generate_candidates(img, config=config)
        assert len(candidates) <= 4
        assert len(candidates) >= 4

    def test_adaptive_candidates_follow_quality_issues(self):
        arr = np.full((300, 300), 120, dtype=np.uint8)
        arr[40:260:7, 30:270] = 130  # low contrast horizontal stripes
        img = Image.fromarray(arr).convert("RGB")
        config = PreprocessConfig(max_candidates=10)
        names = [c.name for c in generate_candidates(img, config=config)]
        quality = assess_quality(img, config)
        assert "low_contrast" in quality.issues
        assert "clahe" in names
        assert "otsu" in names
        assert "upscaled" in names

    def test_enhance_gray_increases_size_for_tiny_image(self):
        img = _text_image(200, 150)
        out = enhance_gray(img)
        assert out.mode == "L"
        assert min(out.size) >= 300
