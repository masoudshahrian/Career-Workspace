"""Extractor behaviour on synthetic documents with deliberate variations."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import FakeOcr

from core.errors import EmptyFile, UnreadableFile
from extractors.chat import ChatExtractor
from extractors.image import ImageExtractor
from extractors.markdown import MarkdownExtractor
from extractors.pdf import PdfExtractor
from extractors.tabular import TabularExtractor
from extractors.text_patterns import numeric_claims
from extractors.xlsx import XlsxExtractor


class TestTextPatterns:
    def test_money_with_ocr_dollar_as_S(self):
        facts = numeric_claims("Total due S56,238.89", source_file="f", source_place="p")
        assert any(f.fact == "claim.money_usd" and f.value == "56238.89" for f in facts)

    def test_trailing_sentence_period_is_not_part_of_value(self):
        facts = numeric_claims("Total due $600000.", source_file="f", source_place="p")
        assert any(f.fact == "claim.money_usd" and f.value == "600000" for f in facts)

    def test_percent_after_celsius_mark_is_temperature(self):
        text = "glycol setpoint changed from -2.0 'C to -1.0 %, and the bypass valve"
        facts = numeric_claims(text, source_file="f", source_place="p")
        assert any(f.fact == "claim.temperature" and f.value == "-1.0" for f in facts)
        assert not any(f.fact == "claim.percent" for f in facts)

    def test_looks_like_text_rejects_glued_noise_token(self):
        from extractors.text_patterns import looks_like_text

        assert looks_like_text("04462414411k444") is False
        assert looks_like_text("Electricity bill total $56,238.89") is True
        assert looks_like_text("150\n200\n300") is True  # numeric table

    def test_is_reliable_text_and_quality_score(self):
        from extractors.text_patterns import is_reliable_text, quality_score

        good = "Electricity bill total $56,238.89"
        assert is_reliable_text(good, None) is True
        assert is_reliable_text(good, 0.20, min_confidence=0.30) is False
        assert is_reliable_text("2\n6\n0\nIH\n9\n0\nil\n1", 0.95) is False
        assert quality_score(good, 0.9) > quality_score(good, 0.4) > 0
        assert quality_score("2\n6\n0\nIH", 0.9) == 0.0


class TestTabular:
    def test_semicolon_csv(self, erp_csv: Path):
        facts = TabularExtractor().extract(erp_csv)
        assert facts
        quantities = [f for f in facts if f.fact == "table.quantity"]
        assert len(quantities) == 4  # all rows incl. the duplicate
        assert {q.value for q in quantities} == {"19878.0", "19833.5", "19952.0"}
        # mixed date formats normalised
        assert {q.period_start for q in quantities} == {"2026-11-02", "2026-11-03"}

    def test_duplicate_row_is_annotated(self, erp_csv: Path):
        facts = TabularExtractor().extract(erp_csv)
        dup = [f for f in facts if "duplicate of row 2" in f.source_place]
        assert dup, "duplicate row must be preserved and annotated"

    def test_comma_csv(self, tmp_input: Path):
        path = tmp_input / "plain.csv"
        path.write_text("date,qty,unit\n2026-01-01,10,L\n2026-01-02,20,L\n", encoding="utf-8")
        facts = TabularExtractor().extract(path)
        assert len([f for f in facts if f.fact == "table.quantity"]) == 2

    def test_empty_file_refused(self, tmp_input: Path):
        path = tmp_input / "empty.csv"
        path.write_text("", encoding="utf-8")
        with pytest.raises(EmptyFile):
            TabularExtractor().extract(path)

    def test_header_only_refused(self, tmp_input: Path):
        path = tmp_input / "header.csv"
        path.write_text("a,b,c\n", encoding="utf-8")
        with pytest.raises(EmptyFile):
            TabularExtractor().extract(path)

    def test_missing_values_are_skipped_not_guessed(self, tmp_input: Path):
        path = tmp_input / "holes.csv"
        path.write_text("qty,unit\n,\n5,L\n", encoding="utf-8")
        facts = TabularExtractor().extract(path)
        assert [f.value for f in facts if f.fact == "table.quantity"] == ["5"]

    def test_corrupted_binary_refused(self, tmp_input: Path):
        path = tmp_input / "corrupt.csv"
        path.write_bytes(b"\x00\x81\xfe garbage")
        with pytest.raises(EmptyFile):
            TabularExtractor().extract(path)

    def test_cp1252_encoding(self, tmp_input: Path):
        path = tmp_input / "win.csv"
        path.write_bytes("prod;qty\ncafé;5\n".encode("cp1252"))
        facts = TabularExtractor().extract(path)
        assert any(f.value == "café" for f in facts)


class TestChat:
    def test_messages_and_speakers(self, chat_txt: Path):
        facts = ChatExtractor().extract(chat_txt)
        messages = [f for f in facts if f.fact == "chat.message"]
        assert len(messages) == 4
        assert messages[0].stated_by == "Nell Okafor"
        assert messages[0].stated_on == "2026-10-05T07:31"

    def test_system_line(self, chat_txt: Path):
        facts = ChatExtractor().extract(chat_txt)
        assert any(f.fact == "chat.system_message" for f in facts)

    def test_numeric_claims_have_units(self, chat_txt: Path):
        facts = ChatExtractor().extract(chat_txt)
        flows = [f for f in facts if f.fact == "claim.flow"]
        assert flows, "m3 per hour must be extracted"
        assert all(f.unit == "m3/h" for f in flows)


class TestXlsx:
    def test_multiple_sheets(self, price_xlsx: Path):
        facts = XlsxExtractor().extract(price_xlsx)
        sheets = {f.source_place.split("'")[1] for f in facts}
        assert {"List", "Update"} <= sheets

    def test_empty_price_cell_is_kept_as_empty(self, price_xlsx: Path):
        facts = XlsxExtractor().extract(price_xlsx)
        # END-202-T has no price -> no numeric fact is invented for it
        assert not any("END-202-T" in f.value for f in facts if f.fact.endswith("price"))
        assert any(f.value == "END-202-T" for f in facts)

    def test_corrupt_xlsx_refused(self, tmp_input: Path):
        path = tmp_input / "bad.xlsx"
        path.write_bytes(b"PK\x03\x04 not really a zip")
        with pytest.raises(UnreadableFile):
            XlsxExtractor().extract(path)


class TestMarkdown:
    def test_structures(self, markdown_md: Path):
        facts = MarkdownExtractor().extract(markdown_md)
        kinds = {f.fact for f in facts}
        assert {"md.heading", "md.item", "md.table_row", "md.paragraph"} <= kinds


class TestPdf:
    def test_text_layer(self, text_pdf: Path):
        facts = PdfExtractor(ocr_factory=lambda: FakeOcr("")).extract(text_pdf)
        page = [f for f in facts if f.fact == "pdf.page_text"]
        assert page and "Maintenance report" in page[0].value
        assert any(f.fact == "claim.money_usd" and f.value == "1234.56" for f in facts)

    def test_scanned_pdf_uses_ocr(self, scanned_pdf: Path):
        facts = PdfExtractor(ocr_factory=lambda: FakeOcr("scanned page 42 kWh")).extract(scanned_pdf)
        assert any(f.fact == "pdf.page_text" and "scanned page" in f.value for f in facts)
        assert any(f.fact == "claim.energy" and f.value == "42" for f in facts)

    def test_scanned_pdf_without_ocr_text_is_uncertain(self, scanned_pdf: Path):
        facts = PdfExtractor(ocr_factory=lambda: FakeOcr("")).extract(scanned_pdf)
        assert any(f.fact == "pdf.page_unreadable" and f.status == "uncertain" for f in facts)

    def test_scanned_pdf_with_ocr_noise_is_uncertain(self, scanned_pdf: Path):
        noise = "2\n6\n0\nIH\n4811\n9\n0\nil\n1\n08\n01\n1 [\nI\n8\nI\n1\n2"
        facts = PdfExtractor(ocr_factory=lambda: FakeOcr(noise)).extract(scanned_pdf)
        assert any(f.fact == "pdf.page_unreadable" and f.status == "uncertain" for f in facts)
        assert not any(f.fact == "pdf.page_text" for f in facts)

    def test_corrupt_pdf_refused(self, tmp_input: Path):
        path = tmp_input / "bad.pdf"
        path.write_bytes(b"%PDF-1.4 broken")
        with pytest.raises(UnreadableFile):
            PdfExtractor(ocr_factory=lambda: FakeOcr("")).extract(path)


class TestImage:
    def test_ocr_text_and_numbers(self, bill_jpg: Path):
        facts = ImageExtractor(ocr_factory=lambda: FakeOcr("Electricity bill total $56,238.89")).extract(bill_jpg)
        assert facts[0].fact == "image.ocr_text"
        assert any(f.fact == "claim.money_usd" and f.value == "56238.89" for f in facts)

    def test_garbage_ocr_refused(self, bill_jpg: Path):
        with pytest.raises(UnreadableFile):
            ImageExtractor(ocr_factory=lambda: FakeOcr("| 1 [ { ] }\n")).extract(bill_jpg)

    def test_fragmented_ocr_noise_refused(self, bill_jpg: Path):
        noise = "2\n6\n0\nIH\n4811\n9\n0\nil\n1\n08\n01\n1 [\nI\n8\nI\n1\n2\n1\n1\n5\nLr\nm\n1\nIl"
        with pytest.raises(UnreadableFile):
            ImageExtractor(ocr_factory=lambda: FakeOcr(noise)).extract(bill_jpg)

    def test_no_ocr_engine_refused(self, bill_jpg: Path):
        def factory():
            raise UnreadableFile("no OCR engine available")
        with pytest.raises(UnreadableFile):
            ImageExtractor(ocr_factory=factory).extract(bill_jpg)

    def test_sideways_image_is_rotated_90_ccw_and_read(self, bill_jpg: Path):
        class RotatingOcr:
            name = "rot-ocr"

            def __init__(self):
                self.sizes = []

            def text_from_image(self, image):
                self.sizes.append(image.size)
                if image.size == (300, 800):  # rotated 90/270: upright now
                    return "Electricity bill total $56,238.89"
                return "2\n6\n0\nIH\n9\n0\nil\n1"

        ocr = RotatingOcr()
        facts = ImageExtractor(ocr_factory=lambda: ocr).extract(bill_jpg)
        assert ocr.sizes[0] == (800, 300)
        assert (300, 800) in ocr.sizes
        assert facts[0].fact == "image.ocr_text"
        assert "rotated 90 degrees counter-clockwise" in facts[0].source_place
        assert any(f.fact == "claim.money_usd" and f.value == "56238.89" for f in facts)

    def test_read_with_rotations_tries_90_180_270_same_direction(self):
        from extractors.image import read_with_rotations
        from PIL import Image

        class LastRotationOcr:
            name = "rot-ocr"

            def __init__(self):
                self.calls = 0

            def text_from_image(self, image):
                self.calls += 1
                if self.calls == 4:
                    return "Electricity bill total $56,238.89"
                return "2\n6\n0\nIH\n9\n0\nil\n1"

        ocr = LastRotationOcr()
        text, angle, _conf = read_with_rotations(ocr, Image.new("RGB", (800, 300), "white"))
        assert ocr.calls == 4
        assert angle == 270
        assert "Electricity" in text

    def test_unreadable_every_orientation_refused_after_three_rotations(self, bill_jpg: Path):
        class CountOcr:
            name = "rot-ocr"

            def __init__(self):
                self.calls = 0

            def text_from_image(self, image):
                self.calls += 1
                return "| 1 [ { ] }\n"

        ocr = CountOcr()
        from core.preprocess import assess_quality, generate_candidates
        from PIL import Image

        with Image.open(bill_jpg) as img:
            candidate_count = len(generate_candidates(img.convert("RGB"), assess_quality(img)))
        with pytest.raises(UnreadableFile) as excinfo:
            ImageExtractor(ocr_factory=lambda: ocr).extract(bill_jpg)
        # phase 1: every candidate at 0 degrees; phase 2: 3 rotations of the
        # original and enhanced candidates (90, 180, 270 counter-clockwise)
        assert candidate_count >= 3
        assert ocr.calls == candidate_count + 3 * 2
        assert "90, 180, 270" in str(excinfo.value)

    def test_exif_orientation_is_applied_before_ocr(self, tmp_input: Path):
        from PIL import Image, ImageDraw

        path = tmp_input / "phone.jpg"
        img = Image.new("RGB", (800, 300), "white")
        ImageDraw.Draw(img).text((20, 100), "Electricity bill", fill="black")
        exif = Image.Exif()
        exif[0x0112] = 6  # rotate 90 CW when displayed
        img.save(path, format="JPEG", exif=exif)

        class SizeOcr:
            name = "size-ocr"

            def __init__(self):
                self.sizes = []

            def text_from_image(self, image):
                self.sizes.append(image.size)
                return "Electricity bill total $56,238.89"

        ocr = SizeOcr()
        ImageExtractor(ocr_factory=lambda: ocr).extract(path)
        assert ocr.sizes == [(300, 800)]

    def test_low_contrast_image_uses_enhanced_view(self, bill_jpg: Path):
        class EnhancedOcr:
            name = "enh-ocr"

            def __init__(self):
                self.calls = 0
                self.saw_gray = False

            def text_from_image(self, image):
                self.calls += 1
                if image.mode == "L":
                    self.saw_gray = True
                    return "Electricity bill total $56,238.89"
                return "2\n6\n0\nIH\n9\n0\nil\n1"

        ocr = EnhancedOcr()
        facts = ImageExtractor(ocr_factory=lambda: ocr).extract(bill_jpg)
        assert ocr.saw_gray
        assert ("enhanced" in facts[0].source_place) or ("grayscale" in facts[0].source_place)
        assert "inverted" not in facts[0].source_place

    def test_dark_background_image_uses_inverted_view(self, bill_jpg: Path):
        import numpy as np

        class InvertedOcr:
            name = "inv-ocr"

            def __init__(self):
                self.calls = 0

            def text_from_image(self, image):
                self.calls += 1
                if image.mode == "L" and float(np.asarray(image).mean()) < 128:
                    return "Electricity bill total $56,238.89"
                return "2\n6\n0\nIH\n9\n0\nil\n1"

        ocr = InvertedOcr()
        facts = ImageExtractor(ocr_factory=lambda: ocr).extract(bill_jpg)
        assert ocr.calls >= 3  # original, grayscale, enhanced, inverted (phase 1)
        assert "inverted" in facts[0].source_place

    def test_low_confidence_garbage_is_refused_not_guessed(self, bill_jpg: Path):
        class LowConfidenceOcr:
            name = "low-conf-ocr"

            def read_with_confidence(self, image):
                return "04462414411k444", 0.05

        with pytest.raises(UnreadableFile) as excinfo:
            ImageExtractor(ocr_factory=LowConfidenceOcr).extract(bill_jpg)
        message = str(excinfo.value)
        assert "no reliable text" in message
        assert "quality" in message

    def test_best_candidate_selected_by_measurable_score(self, bill_jpg: Path):
        class TwoQualityOcr:
            name = "two-quality-ocr"

            def read_with_confidence(self, image):
                if image.mode == "L":
                    return "Electricity bill total $56,238.89", 0.90
                return "DRAFT INVOICE COPY", 0.40

        facts = ImageExtractor(ocr_factory=TwoQualityOcr).extract(bill_jpg)
        # original readable but weak; the stronger grayscale/enhanced candidate wins
        assert ("enhanced" in facts[0].source_place) or ("grayscale" in facts[0].source_place)
        assert any(f.fact == "claim.money_usd" and f.value == "56238.89" for f in facts)

    def test_diagnostics_folder_saves_candidates_and_results(self, bill_jpg: Path, tmp_path: Path):
        diag = tmp_path / "diagnostics"
        facts = ImageExtractor(
            ocr_factory=lambda: FakeOcr("Electricity bill total $56,238.89"),
            diagnostics_dir=diag,
        ).extract(bill_jpg)
        folder = diag / "bill"
        assert (folder / "ocr_results.json").is_file()
        assert (folder / "ocr_original.txt").is_file()
        assert (folder / "ocr_selected.txt").is_file()
        assert (folder / "selected.png").is_file()
        assert any(p.name.startswith("cand00_original") for p in folder.iterdir())
        assert "56,238.89" in (folder / "ocr_selected.txt").read_text(encoding="utf-8")
        assert facts[0].fact == "image.ocr_text"

    def test_rgba_png_is_converted_to_rgb(self, tmp_input: Path):
        from PIL import Image, ImageDraw

        path = tmp_input / "shot.png"
        img = Image.new("RGBA", (800, 300), (255, 255, 255, 255))
        ImageDraw.Draw(img).text((20, 100), "Electricity bill", fill=(0, 0, 0, 255))
        img.save(path, format="PNG")

        class ModeOcr:
            name = "mode-ocr"

            def __init__(self):
                self.modes = []

            def text_from_image(self, image):
                self.modes.append(image.mode)
                return "Electricity bill total $56,238.89"

        ocr = ModeOcr()
        ImageExtractor(ocr_factory=lambda: ocr).extract(path)
        assert ocr.modes == ["RGB"]

    def test_corrupt_image_refused(self, tmp_input: Path):
        path = tmp_input / "bad.jpg"
        path.write_bytes(b"\xff\xd8 not an image")
        with pytest.raises(UnreadableFile):
            ImageExtractor(ocr_factory=lambda: FakeOcr("x")).extract(path)
