"""Native OOXML DOCX text/table extraction (new CareerPilot code)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from ._internal import AdapterLimits, AdapterRefusal, ProcessedContent, build_blocks
from .contracts import DocumentPage, ErrorCodes

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _paragraph_text(paragraph: ET.Element) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        if node.tag == _W + "t":
            parts.append(node.text or "")
        elif node.tag == _W + "tab":
            parts.append("\t")
        elif node.tag in (_W + "br", _W + "cr"):
            parts.append("\n")
        elif node.tag == _W + "noBreakHyphen":
            parts.append("-")
    return "".join(parts).strip()


def _style_names(styles_root: ET.Element | None) -> dict[str, str]:
    if styles_root is None:
        return {}
    names: dict[str, str] = {}
    for style in styles_root.findall(_W + "style"):
        style_id = style.get(_W + "styleId")
        name_node = style.find(_W + "name")
        name = name_node.get(_W + "val") if name_node is not None else ""
        if style_id:
            names[style_id] = (name or "").strip()
    return names


def _classify_paragraph(paragraph: ET.Element, style_names: dict[str, str]) -> str:
    props = paragraph.find(_W + "pPr")
    style_id = ""
    if props is not None:
        if props.find(_W + "numPr") is not None:
            return "list_item"
        style_node = props.find(_W + "pStyle")
        if style_node is not None:
            style_id = style_node.get(_W + "val") or ""
    if style_id:
        name = style_names.get(style_id, style_id).lower().replace(" ", "")
        if name.startswith(("heading", "title")) or style_id.lower().startswith(("heading", "title")):
            return "heading"
        if name.startswith("list") or style_id.lower().startswith("list"):
            return "list_item"
    return "paragraph"


def _read_package(path: Path, limits: AdapterLimits) -> tuple[bytes, bytes | None, bool]:
    try:
        with path.open("rb") as handle:
            header = handle.read(8)
    except OSError as exc:
        raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "Cannot read DOCX file") from exc
    if header == _OLE_MAGIC:
        raise AdapterRefusal(
            ErrorCodes.ENCRYPTED_DOCUMENT,
            "Encrypted or legacy binary DOCX is not supported",
        )
    try:
        with zipfile.ZipFile(path) as package:
            names = set(package.namelist())
            if "word/document.xml" not in names:
                raise AdapterRefusal(
                    ErrorCodes.UNREADABLE_FILE, "DOCX is missing word/document.xml"
                )
            document_info = package.getinfo("word/document.xml")
            if document_info.file_size > limits.max_docx_xml_bytes:
                raise AdapterRefusal(
                    ErrorCodes.FILE_TOO_LARGE, "DOCX document XML exceeds size limit"
                )
            document_xml = package.read("word/document.xml")
            styles_xml: bytes | None = None
            if "word/styles.xml" in names:
                info = package.getinfo("word/styles.xml")
                if info.file_size <= limits.max_docx_xml_bytes:
                    styles_xml = package.read("word/styles.xml")
            has_media = any(
                name.startswith("word/media/") and not name.endswith("/") for name in names
            )
            return document_xml, styles_xml, has_media
    except zipfile.BadZipFile as exc:
        raise AdapterRefusal(
            ErrorCodes.UNREADABLE_FILE, "DOCX is not a valid ZIP/OOXML package"
        ) from exc
    except OSError as exc:
        raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "Cannot read DOCX package") from exc


def process_docx(path: Path, limits: AdapterLimits) -> ProcessedContent:
    document_xml, styles_xml, has_media = _read_package(path, limits)
    try:
        root = ET.fromstring(document_xml)
        styles_root = ET.fromstring(styles_xml) if styles_xml else None
    except ET.ParseError as exc:
        raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "DOCX XML is malformed") from exc

    body = root.find(_W + "body")
    if body is None:
        raise AdapterRefusal(ErrorCodes.UNREADABLE_FILE, "DOCX document body is missing")

    style_names = _style_names(styles_root)
    items: list[tuple[str, str, str, tuple[float, float, float, float] | None]] = []

    for child in body:
        if child.tag == _W + "p":
            text = _paragraph_text(child)
            if text:
                kind = _classify_paragraph(child, style_names)
                items.append((text, kind, "docx_native", None))
        elif child.tag == _W + "tbl":
            for row in child.findall(_W + "tr"):
                for cell in row.findall(_W + "tc"):
                    cell_parts = [
                        text
                        for text in (_paragraph_text(p) for p in cell.findall(_W + "p"))
                        if text
                    ]
                    text = "\n".join(cell_parts).strip()
                    if text:
                        items.append((text, "table_cell", "docx_native", None))

    if not items:
        if has_media:
            raise AdapterRefusal(
                ErrorCodes.IMAGE_ONLY_DOCX,
                "DOCX contains image media but no native text; convert or refuse",
            )
        raise AdapterRefusal(ErrorCodes.EMPTY_FILE, "DOCX contains no extractable text")

    page = DocumentPage(
        number=1,
        width=None,
        height=None,
        text_origin="native",
        blocks=build_blocks(items, page_number=1),
        confidence=None,
        confidence_scope="none",
    )
    return ProcessedContent(pages=(page,), engine="native")
