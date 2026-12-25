"""Shared fixtures: all test documents are generated at test time."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PKG_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PKG_ROOT))


@pytest.fixture()
def tmp_input(tmp_path: Path) -> Path:
    folder = tmp_path / "input"
    folder.mkdir()
    return folder


@pytest.fixture()
def erp_csv(tmp_input: Path) -> Path:
    path = tmp_input / "erp_export.csv"
    path.write_text(
        "Prod. order;Material;Material description;Line;Posting date;Qty;UoM;Plant batch;Entered by\n"
        "PO-1;CL-P15;Lumera Classic 1.5L PET 6x;B;2026-11-02;19878.0;L;B1;PACK-B1\n"
        "PO-2;CL-C33;Lumera Classic 330ml can 24x;A;02/11/2026;19833,5;L;B2;PACK-A2\n"
        "PO-3;LE-P15;Lumera Lemon 1.5L PET 6x;B;03/11/2026;19952,0;L;B3;PACK-B2\n"
        "PO-1;CL-P15;Lumera Classic 1.5L PET 6x;B;2026-11-02;19878.0;L;B1;PACK-B1\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def chat_txt(tmp_input: Path) -> Path:
    path = tmp_input / "chat.txt"
    path.write_text(
        "Chat export\n"
        "\n"
        "05/10/2026, 07:31 - Nell Okafor: Plan for this week is on the shared drive.\n"
        "05/10/2026, 09:02 - Dario Vance: Line A filler stopped again this morning.\n"
        "05/10/2026, 09:10 - Imre Kader: Filler A was waiting for the tunnel, not a filler fault.\n"
        "17/11/2026, 10:20 - Imre Kader: RO unit is fouled. Only 2.5 m3 per hour since yesterday. Normal is 14.\n"
        "30/10/2026, 16:05 - Ravi Lindqvist left\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def price_xlsx(tmp_input: Path) -> Path:
    import openpyxl

    path = tmp_input / "prices.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "List"
    ws.append(["Supplier price list"])
    ws.append(["Code", "Description", "Unit", "Price ($)"])
    ws.append(["CAN-330-B", "Can body", "per 1,000", 96.4])
    ws.append(["END-202-T", "Can end", "per 1,000", None])
    ws2 = wb.create_sheet("Update")
    ws2.append(["Code", "New price ($)"])
    ws2.append(["CAN-330-B", 106.04])
    empty = wb.create_sheet("Empty")
    _ = empty
    wb.save(path)
    return path


@pytest.fixture()
def markdown_md(tmp_input: Path) -> Path:
    path = tmp_input / "spec.md"
    path.write_text(
        "# Fact store\n\n## Why\n\nThe assistant must answer questions.\n\n"
        "- one row per key\n- newer replaces older\n\n| Column | Meaning |\n|---|---|\n| key | what |\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def text_pdf(tmp_input: Path) -> Path:
    """A PDF with a real text layer (generated with pymupdf)."""
    import pymupdf

    path = tmp_input / "report.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Maintenance report\nRO permeate 2.5 m3/h\nTotal cost $1,234.56")
    doc.save(path)
    doc.close()
    return path


@pytest.fixture()
def scanned_pdf(tmp_input: Path) -> Path:
    """A PDF whose page is an image only (no text layer)."""
    import io

    import pymupdf
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (600, 200), "white")
    ImageDraw.Draw(img).text((20, 80), "scanned page 42 kWh", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    path = tmp_input / "scan.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=200)
    page.insert_image(pymupdf.Rect(0, 0, 600, 200), stream=buf.getvalue())
    doc.save(path)
    doc.close()
    return path


@pytest.fixture()
def bill_jpg(tmp_input: Path) -> Path:
    from PIL import Image, ImageDraw

    path = tmp_input / "bill.jpg"
    img = Image.new("RGB", (800, 300), "white")
    ImageDraw.Draw(img).text((20, 100), "Electricity bill total $56,238.89", fill="black")
    img.save(path, format="JPEG")
    return path


class FakeOcr:
    """Deterministic OCR stand-in for tests (no tesseract needed)."""

    name = "fake-ocr"

    def __init__(self, text: str) -> None:
        self.text = text

    def text_from_image(self, image) -> str:
        return self.text
