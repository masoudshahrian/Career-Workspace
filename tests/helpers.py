"""Synthetic test helpers and fake OCR engines (no real CV or PII)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

DOCX_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def make_docx(
    path: Path,
    body_xml: str,
    *,
    styles_xml: str | None = None,
    media: bool = False,
) -> Path:
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{DOCX_W}"><w:body>{body_xml}</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("[Content_Types].xml", CONTENT_TYPES)
        package.writestr("_rels/.rels", ROOT_RELS)
        package.writestr("word/document.xml", document_xml)
        if styles_xml:
            package.writestr("word/styles.xml", styles_xml)
        if media:
            package.writestr("word/media/image1.png", b"synthetic-media-placeholder")
    return path


def docx_styles() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{DOCX_W}">'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/></w:style>'
        "</w:styles>"
    )


def p_text(text: str, *, style: str | None = None, numbered: bool = False) -> str:
    props = ""
    if numbered:
        props += "<w:numPr><w:ilvl w:val=\"0\"/><w:numId w:val=\"1\"/></w:numPr>"
    if style:
        props += f'<w:pStyle w:val="{style}"/>'
    ppr = f"<w:pPr>{props}</w:pPr>" if props else ""
    return f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"


def make_png(
    path: Path,
    *,
    size: tuple[int, int] = (900, 300),
    text: str = "SYNTHETIC SAMPLE DOCUMENT",
    font_size: int | None = None,
    font_path: str | None = None,
) -> Path:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    if font_size and font_path:
        from PIL import ImageFont

        font = ImageFont.truetype(font_path, font_size)
    else:
        font = None
    draw.text((40, max(20, size[1] // 3)), text, fill="black", font=font)
    image.save(path)
    return path


def png_bytes() -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (900, 300), "white")
    draw = ImageDraw.Draw(image)
    for index in range(4):
        draw.rectangle((40, 40 + index * 55, 860, 75 + index * 55), fill=(40, 40, 40))
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def make_text_pdf(path: Path, pages: list[str]) -> Path:
    import pymupdf

    document = pymupdf.open()
    for text in pages:
        page = document.new_page(width=595, height=842)
        page.insert_textbox(pymupdf.Rect(72, 72, 523, 770), text, fontsize=12)
    document.save(path)
    document.close()
    return path


def make_mixed_pdf(path: Path, *, text_pages: list[str], image_pages: int) -> Path:
    import pymupdf

    document = pymupdf.open()
    for text in text_pages:
        page = document.new_page(width=595, height=842)
        page.insert_textbox(pymupdf.Rect(72, 72, 523, 770), text, fontsize=12)
    for _ in range(image_pages):
        page = document.new_page(width=595, height=842)
        page.insert_image(pymupdf.Rect(50, 50, 545, 215), stream=png_bytes())
    document.save(path)
    document.close()
    return path


def make_encrypted_pdf(path: Path) -> Path:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Encrypted sample content")
    document.save(
        path,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner-secret",
        user_pw="user-secret",
    )
    document.close()
    return path


class FakeOcr:
    name = "fake-ocr"

    def __init__(self, text: str, confidence: float = 0.92) -> None:
        self.text = text
        self.confidence = confidence
        self.calls = 0

    def text_from_image(self, image: Image.Image) -> str:
        self.calls += 1
        return self.text

    def read_with_confidence(self, image: Image.Image) -> tuple[str, float]:
        self.calls += 1
        return self.text, self.confidence


class FakeOcrNoConfidence:
    name = "fake-ocr-no-conf"

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    def text_from_image(self, image: Image.Image) -> str:
        self.calls += 1
        return self.text
